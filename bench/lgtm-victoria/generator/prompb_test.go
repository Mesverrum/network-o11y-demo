package main

import (
	"bytes"
	"testing"
)

func TestEncodeWriteContainsMetricName(t *testing.T) {
	raw := encodeWrite([]sample{{
		labels: [][2]string{{"__name__", "bench_up"}, {"wave", "w1"}},
		ts:     1_700_000_000_000,
		value:  1,
	}})
	if !bytes.Contains(raw, []byte("bench_up")) {
		t.Fatal("metric name missing from protobuf")
	}
	if !bytes.Contains(raw, []byte("w1")) {
		t.Fatal("wave label missing from protobuf")
	}
	if len(raw) < 20 {
		t.Fatalf("payload too small: %d", len(raw))
	}
}

func TestEncodeLogsContainsResourceAndBody(t *testing.T) {
	raw := encodeLogs("w1", 10, 2, 123)
	for _, want := range [][]byte{
		[]byte("service.name"),
		[]byte("bench"),
		[]byte("wave"),
		[]byte("bench wave=w1 seq=10 status=ok"),
	} {
		if !bytes.Contains(raw, want) {
			t.Fatalf("encoded logs do not contain %q", want)
		}
	}
}
