// A small deterministic workload with a bounded fault model and no external targets.
package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"regexp"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

type object = map[string]any

var buckets = []float64{.01, .05, .1, .3, .5, 1, 2.5}

type metrics struct {
	sync.Mutex
	ok, failed int
	sum        float64
	counts     [7]int
	dropped    atomic.Int64
}

func (m *metrics) observe(code int, seconds float64) {
	m.Lock()
	defer m.Unlock()
	if code == 200 {
		m.ok++
	} else {
		m.failed++
	}
	m.sum += seconds
	for i, upper := range buckets {
		if seconds <= upper {
			m.counts[i]++
		}
	}
}
func (m *metrics) serve(w http.ResponseWriter, _ *http.Request) {
	m.Lock()
	defer m.Unlock()
	w.Header().Set("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
	fmt.Fprintf(w, "# TYPE shop_requests_total counter\nshop_requests_total{code=\"200\"} %d\nshop_requests_total{code=\"503\"} %d\n", m.ok, m.failed)
	fmt.Fprintln(w, "# TYPE shop_duration_seconds histogram")
	for i, b := range buckets {
		fmt.Fprintf(w, "shop_duration_seconds_bucket{le=\"%g\"} %d\n", b, m.counts[i])
	}
	fmt.Fprintf(w, "shop_duration_seconds_bucket{le=\"+Inf\"} %d\nshop_duration_seconds_count %d\nshop_duration_seconds_sum %g\n", m.ok+m.failed, m.ok+m.failed, m.sum)
	fmt.Fprintf(w, "# TYPE shop_export_failures_total counter\nshop_export_failures_total %d\n", m.dropped.Load())
}

type record struct {
	role, trace, span, parent, path string
	code                            int
	start, end                      time.Time
}

func identifier(n int) string {
	b := make([]byte, n)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return hex.EncodeToString(b)
}

var w3c = regexp.MustCompile("^00-([0-9a-f]{32})-([0-9a-f]{16})-01$")

func contextIDs(header string) (string, string) {
	m := w3c.FindStringSubmatch(header)
	if m == nil || m[1] == strings.Repeat("0", 32) || m[2] == strings.Repeat("0", 16) {
		return identifier(16), ""
	}
	return m[1], m[2]
}
func attr(k, s string) object { return object{"key": k, "value": object{"stringValue": s}} }

// Emit OTLP/HTTP JSON. The collector handles batching and backend-specific exports.
func (r record) payloads() map[string]object {
	resource := object{"attributes": []object{attr("service.name", r.role), attr("deployment.environment.name", "lab")}}
	start, end := fmt.Sprint(r.start.UnixNano()), fmt.Sprint(r.end.UnixNano())
	status := 1
	severity := "INFO"
	if r.code >= 500 {
		status = 2
		severity = "ERROR"
	}
	span := object{"traceId": r.trace, "spanId": r.span, "name": "GET " + r.path, "kind": 2,
		"startTimeUnixNano": start, "endTimeUnixNano": end, "status": object{"code": status},
		"attributes": []object{attr("http.route", r.path), attr("http.request.method", "GET"),
			{"key": "http.response.status_code", "value": object{"intValue": fmt.Sprint(r.code)}}}}
	if r.parent != "" {
		span["parentSpanId"] = r.parent
	}
	body := fmt.Sprintf("service=%s route=%s status=%d duration_ms=%d trace_id=%s", r.role, r.path, r.code, r.end.Sub(r.start).Milliseconds(), r.trace)
	entry := object{"timeUnixNano": end, "traceId": r.trace, "spanId": r.span, "severityText": severity, "body": object{"stringValue": body}}
	return map[string]object{
		"traces": {"resourceSpans": []object{{"resource": resource, "scopeSpans": []object{{"spans": []object{span}}}}}},
		"logs":   {"resourceLogs": []object{{"resource": resource, "scopeLogs": []object{{"logRecords": []object{entry}}}}}},
	}
}
func send(client *http.Client, url string, payload object) error {
	b, err := json.Marshal(payload)
	if err != nil {
		return err
	}
	resp, err := client.Post(url, "application/json", bytes.NewReader(b))
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return fmt.Errorf("collector HTTP %d", resp.StatusCode)
	}
	var result struct {
		Partial map[string]any `json:"partialSuccess"`
	}
	if err = json.NewDecoder(resp.Body).Decode(&result); err != nil && err != io.EOF {
		return err
	}
	if len(result.Partial) > 0 {
		return fmt.Errorf("partial export: %v", result.Partial)
	}
	return nil
}

type app struct {
	role, inventory, collector string
	client                     *http.Client
	metrics                    metrics
	queue                      chan record
}

func (a *app) export() {
	for r := range a.queue {
		for signal, payload := range r.payloads() {
			if err := send(a.client, a.collector+"/v1/"+signal, payload); err != nil {
				a.metrics.dropped.Add(1)
				log.Print(signal, ": ", err)
			}
		}
	}
}
func (a *app) order(w http.ResponseWriter, req *http.Request) {
	mode := req.URL.Query().Get("mode")
	if mode == "" {
		mode = "ok"
	}
	if mode != "ok" && mode != "slow" && mode != "fail" {
		http.Error(w, "choose ok, slow or fail", 400)
		return
	}
	r := record{role: a.role, span: identifier(8), path: req.URL.Path, start: time.Now(), code: 200}
	r.trace, r.parent = contextIDs(req.Header.Get("traceparent"))
	if a.role == "checkout" {
		sub, err := http.NewRequestWithContext(req.Context(), "GET", a.inventory+"/stock?mode="+mode, nil)
		if err == nil {
			sub.Header.Set("traceparent", "00-"+r.trace+"-"+r.span+"-01")
			resp, e := a.client.Do(sub)
			if e == nil {
				io.Copy(io.Discard, resp.Body)
				resp.Body.Close()
				if resp.StatusCode != 200 {
					r.code = 503
				}
			} else {
				r.code = 503
			}
		} else {
			r.code = 503
		}
	} else if mode == "fail" {
		r.code = 503
	} else if mode == "slow" {
		time.Sleep(420 * time.Millisecond)
	}
	r.end = time.Now()
	a.metrics.observe(r.code, r.end.Sub(r.start).Seconds())
	select {
	case a.queue <- r:
	default:
		a.metrics.dropped.Add(1)
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(r.code)
	json.NewEncoder(w).Encode(object{"service": r.role, "trace_id": r.trace, "status": r.code})
}

type inbox struct {
	sync.Mutex
	firing, resolved int
}

func (i *inbox) receive(w http.ResponseWriter, r *http.Request) {
	var msg struct {
		Alerts []struct {
			Status string
			Labels map[string]string
		}
	}
	if json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20)).Decode(&msg) != nil {
		http.Error(w, "invalid JSON", 400)
		return
	}
	i.Lock()
	defer i.Unlock()
	for _, a := range msg.Alerts {
		if a.Labels["alertname"] == "CheckoutFastBurn" {
			switch a.Status {
			case "firing":
				i.firing++
			case "resolved":
				i.resolved++
			}
		}
		log.Printf("notification alert=%q status=%q", a.Labels["alertname"], a.Status)
	}
	w.WriteHeader(200)
}
func (i *inbox) status(w http.ResponseWriter, _ *http.Request) {
	i.Lock()
	defer i.Unlock()
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(object{"firing": i.firing, "resolved": i.resolved})
}

func env(k, d string) string {
	if s := os.Getenv(k); s != "" {
		return s
	}
	return d
}
func load(ctx context.Context, client *http.Client, base string) {
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()
	for n := 1; ; n++ {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
		mode := "ok"
		if n%40 == 0 {
			mode = "slow"
		}
		resp, err := client.Get(base + "/checkout?mode=" + mode)
		if err == nil {
			io.Copy(io.Discard, resp.Body)
			resp.Body.Close()
		}
	}
}
func main() {
	role := env("ROLE", "checkout")
	mux := http.NewServeMux()
	mux.HandleFunc("GET /health", func(w http.ResponseWriter, _ *http.Request) { fmt.Fprintln(w, "ok") })
	client := &http.Client{Timeout: 2500 * time.Millisecond}
	switch role {
	case "checkout", "inventory":
		a := &app{role: role, inventory: env("INVENTORY", "http://inventory:8080"), collector: env("COLLECTOR", "http://collector:4318"), client: client, queue: make(chan record, 128)}
		go a.export()
		route := "/checkout"
		if role == "inventory" {
			route = "/stock"
		}
		mux.HandleFunc("GET "+route, a.order)
		mux.HandleFunc("GET /metrics", a.metrics.serve)
	case "inbox":
		i := &inbox{}
		mux.HandleFunc("POST /notify", i.receive)
		mux.HandleFunc("GET /alerts", i.status)
	case "traffic":
		go load(context.Background(), client, env("CHECKOUT", "http://checkout:8080"))
	default:
		log.Fatal("invalid role")
	}
	s := http.Server{Addr: env("LISTEN", ":8080"), Handler: mux, ReadHeaderTimeout: 3 * time.Second}
	log.Fatal(s.ListenAndServe())
}
