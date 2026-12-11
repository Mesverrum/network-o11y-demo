package main

import (
	"encoding/binary"
	"fmt"
	"math"
)

type sample struct {
	labels [][2]string
	ts     int64
	value  float64
}

func varint(n uint64) []byte {
	out := make([]byte, 0, 10)
	for n >= 0x80 {
		out = append(out, byte(n)|0x80)
		n >>= 7
	}
	return append(out, byte(n))
}

func protoBytes(field int, b []byte) []byte {
	out := []byte{byte(field<<3 | 2)}
	out = append(out, varint(uint64(len(b)))...)
	return append(out, b...)
}

func protoString(field int, s string) []byte {
	return protoBytes(field, []byte(s))
}

func protoVarint(field int, n uint64) []byte {
	out := []byte{byte(field<<3 | 0)}
	return append(out, varint(n)...)
}

func protoDouble(field int, v float64) []byte {
	out := make([]byte, 9)
	out[0] = byte(field<<3 | 1)
	binary.LittleEndian.PutUint64(out[1:], math.Float64bits(v))
	return out
}

func protoFixed64(field int, v uint64) []byte {
	out := make([]byte, 9)
	out[0] = byte(field<<3 | 1)
	binary.LittleEndian.PutUint64(out[1:], v)
	return out
}

func encodeLabel(name, value string) []byte {
	body := append(protoString(1, name), protoString(2, value)...)
	return protoBytes(1, body)
}

func encodeSample(ts int64, value float64) []byte {
	body := append(protoDouble(1, value), protoVarint(2, uint64(ts))...)
	return protoBytes(2, body)
}

func encodeWrite(samples []sample) []byte {
	var body []byte
	for _, s := range samples {
		var series []byte
		for _, label := range s.labels {
			series = append(series, encodeLabel(label[0], label[1])...)
		}
		series = append(series, encodeSample(s.ts, s.value)...)
		body = append(body, protoBytes(1, series)...)
	}
	return body
}

func encodeAnyString(value string) []byte {
	return protoString(1, value)
}

func encodeKeyValue(key, value string) []byte {
	body := append(protoString(1, key), protoBytes(2, encodeAnyString(value))...)
	return body
}

func encodeLogs(wave string, sampleIdx, batch int, ts uint64) []byte {
	resource := protoBytes(1, encodeKeyValue("service.name", "bench"))
	var scopeLogs []byte
	for i := 0; i < batch; i++ {
		var record []byte
		record = append(record, protoFixed64(1, ts+uint64(i))...)
		record = append(record, protoString(3, "INFO")...)
		body := fmt.Sprintf("bench wave=%s seq=%d status=ok", wave, sampleIdx+i)
		record = append(record, protoBytes(5, encodeAnyString(body))...)
		record = append(record, protoBytes(6, encodeKeyValue("wave", wave))...)
		scopeLogs = append(scopeLogs, protoBytes(2, record)...)
	}
	resourceLogs := append(protoBytes(1, resource), protoBytes(2, scopeLogs)...)
	return protoBytes(1, resourceLogs)
}
