package main

import (
	"bytes"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"math"
	"net/http"
	"os"
	"sort"
	"strconv"
	"time"

	"github.com/golang/snappy"
)

type result struct {
	Kind           string         `json:"kind"`
	URL            string         `json:"url"`
	Wave           string         `json:"wave"`
	Rate           int            `json:"rate"`
	Seconds        int            `json:"seconds"`
	Sent           int            `json:"sent"`
	OK             int            `json:"ok"`
	Failed         int            `json:"failed"`
	Status         map[string]int `json:"status"`
	LatencyMS      map[string]float64 `json:"latency_ms"`
	ElapsedS       float64        `json:"elapsed_s"`
	AchievedPerS   float64        `json:"achieved_per_s"`
	Behind         int            `json:"behind"`
	TraceIDs       []string       `json:"trace_ids,omitempty"`
	FirstError     string         `json:"first_error,omitempty"`
}

func main() {
	kind := flag.String("kind", "metrics", "metrics, logs, or traces")
	rawURL := flag.String("url", "", "ingest URL")
	rate := flag.Int("rate", 1000, "events per second")
	seconds := flag.Int("seconds", 10, "measurement window")
	series := flag.Int("series", 1000, "metric series cardinality")
	wave := flag.String("wave", "w1", "label stamped on this step")
	batch := flag.Int("batch", 0, "events per request; 0 picks a default")
	flag.Parse()
	if *rawURL == "" || *rate < 1 || *seconds < 1 {
		fmt.Fprintln(os.Stderr, "url, rate, and seconds are required")
		os.Exit(2)
	}
	if *batch == 0 {
		switch *kind {
		case "traces":
			*batch = 40
		case "logs":
			*batch = 200
		default:
			*batch = 500
		}
	}

	client := &http.Client{
		Timeout: 15 * time.Second,
		Transport: &http.Transport{
			MaxIdleConns:        32,
			MaxIdleConnsPerHost: 32,
			IdleConnTimeout:     30 * time.Second,
		},
	}
	out := result{
		Kind:    *kind,
		URL:     *rawURL,
		Wave:    *wave,
		Rate:    *rate,
		Seconds: *seconds,
		Status:  map[string]int{},
	}
	start := time.Now()
	end := start.Add(time.Duration(*seconds) * time.Second)
	var latencies []float64
	next := start
	sampleIdx := 0
	for time.Now().Before(end) {
		if wait := time.Until(next); wait > 0 {
			time.Sleep(wait)
		}
		slot := time.Now()
		n, ids, errText, code, lat := postBatch(client, *kind, *rawURL, *wave, *series, sampleIdx, *batch, slot)
		sampleIdx += n
		out.Sent += n
		out.Status[strconv.Itoa(code)]++
		if code >= 200 && code < 300 {
			out.OK += n
		} else {
			out.Failed += n
			if out.FirstError == "" {
				out.FirstError = errText
			}
		}
		if len(ids) > 0 && len(out.TraceIDs) < 5 {
			out.TraceIDs = append(out.TraceIDs, ids...)
			if len(out.TraceIDs) > 5 {
				out.TraceIDs = out.TraceIDs[:5]
			}
		}
		latencies = append(latencies, lat)
		budget := time.Duration(float64(*batch) / float64(*rate) * float64(time.Second))
		if budget < time.Millisecond {
			budget = time.Millisecond
		}
		if time.Since(slot) > budget {
			out.Behind++
			next = time.Now()
		} else {
			next = slot.Add(budget)
		}
	}
	out.ElapsedS = time.Since(start).Seconds()
	if out.ElapsedS > 0 {
		out.AchievedPerS = float64(out.OK) / out.ElapsedS
	}
	out.LatencyMS = map[string]float64{
		"p50": percentile(latencies, 0.50),
		"p95": percentile(latencies, 0.95),
		"p99": percentile(latencies, 0.99),
	}
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	if err := enc.Encode(out); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func postBatch(client *http.Client, kind, rawURL, wave string, series, sampleIdx, batch int, slot time.Time) (int, []string, string, int, float64) {
	var body []byte
	var ids []string
	var header string
	switch kind {
	case "metrics":
		body = metricsBody(wave, series, sampleIdx, batch, slot)
		header = "prometheus"
	case "logs":
		body = logsBody(wave, sampleIdx, batch, slot)
		header = "protobuf"
	case "traces":
		body, ids = tracesBody(wave, sampleIdx, batch, slot)
		header = "json"
	default:
		return batch, nil, "unknown kind", 0, 0
	}
	req, err := http.NewRequest(http.MethodPost, rawURL, bytes.NewReader(body))
	if err != nil {
		return batch, ids, err.Error(), 0, 0
	}
	if header == "prometheus" {
		req.Header.Set("Content-Type", "application/x-protobuf")
		req.Header.Set("Content-Encoding", "snappy")
		req.Header.Set("X-Prometheus-Remote-Write-Version", "0.1.0")
	} else if header == "protobuf" {
		req.Header.Set("Content-Type", "application/x-protobuf")
	} else {
		req.Header.Set("Content-Type", "application/json")
	}
	req.Header.Set("User-Agent", "stackbench")
	t0 := time.Now()
	resp, err := client.Do(req)
	lat := float64(time.Since(t0).Microseconds()) / 1000
	if err != nil {
		return batch, ids, err.Error(), 0, lat
	}
	defer resp.Body.Close()
	slurp, _ := io.ReadAll(io.LimitReader(resp.Body, 400))
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return batch, ids, fmt.Sprintf("HTTP %d %s", resp.StatusCode, string(slurp)), resp.StatusCode, lat
	}
	return batch, ids, "", resp.StatusCode, lat
}

func metricsBody(wave string, series, sampleIdx, batch int, slot time.Time) []byte {
	if series < 1 {
		series = 1
	}
	ts := slot.UnixMilli()
	points := make([]sample, 0, batch)
	for i := 0; i < batch; i++ {
		id := (sampleIdx + i) % series
		points = append(points, sample{
			labels: [][2]string{
				{"__name__", "bench_up"},
				{"job", "stackbench"},
				{"series", fmt.Sprintf("%05d", id)},
				{"wave", wave},
			},
			ts:    ts,
			value: 1,
		})
	}
	return snappy.Encode(nil, encodeWrite(points))
}

func logsBody(wave string, sampleIdx, batch int, slot time.Time) []byte {
	return encodeLogs(wave, sampleIdx, batch, uint64(slot.UnixNano()))
}

func tracesBody(wave string, sampleIdx, batch int, slot time.Time) ([]byte, []string) {
	spansPer := 4
	if batch < spansPer {
		spansPer = batch
	}
	var ids []string
	var resourceSpans []any
	base := slot.UnixNano()
	for offset := 0; offset < batch; offset += spansPer {
		traceID := randomHex(16)
		ids = append(ids, traceID)
		parent := randomHex(8)
		spans := make([]any, 0, spansPer)
		for s := 0; s < spansPer && offset+s < batch; s++ {
			span := map[string]any{
				"traceId":           traceID,
				"spanId":            randomHex(8),
				"name":              "bench",
				"startTimeUnixNano": strconv.FormatInt(base+int64(offset+s), 10),
				"endTimeUnixNano":   strconv.FormatInt(base+int64(offset+s)+1000, 10),
				"attributes":        []any{attr("wave", wave), attr("seq", strconv.Itoa(sampleIdx+offset+s))},
			}
			if s == 0 {
				span["spanId"] = parent
			} else {
				span["parentSpanId"] = parent
			}
			spans = append(spans, span)
		}
		resourceSpans = append(resourceSpans, map[string]any{
			"resource":   map[string]any{"attributes": []any{attr("service.name", "bench")}},
			"scopeSpans": []any{map[string]any{"spans": spans}},
		})
	}
	raw, _ := json.Marshal(map[string]any{"resourceSpans": resourceSpans})
	return raw, ids
}

func attr(key, value string) map[string]any {
	return map[string]any{
		"key": key,
		"value": map[string]any{
			"stringValue": value,
		},
	}
}

func randomHex(n int) string {
	buf := make([]byte, n)
	if _, err := rand.Read(buf); err != nil {
		panic(err)
	}
	return hex.EncodeToString(buf)
}

func percentile(values []float64, p float64) float64 {
	if len(values) == 0 {
		return 0
	}
	cp := append([]float64(nil), values...)
	sort.Float64s(cp)
	idx := int(math.Ceil(p*float64(len(cp)))) - 1
	if idx < 0 {
		idx = 0
	}
	if idx >= len(cp) {
		idx = len(cp) - 1
	}
	return math.Round(cp[idx]*100) / 100
}
