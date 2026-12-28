package main

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestChain(t *testing.T) {
	inv := &app{role: "inventory", queue: make(chan record, 4)}
	s := httptest.NewServer(http.HandlerFunc(inv.order))
	defer s.Close()
	shop := &app{role: "checkout", inventory: s.URL, client: s.Client(), queue: make(chan record, 4)}
	for _, tc := range []struct {
		mode   string
		status int
	}{{"ok", 200}, {"slow", 200}, {"fail", 503}, {"other", 400}} {
		t.Run(tc.mode, func(t *testing.T) {
			w := httptest.NewRecorder()
			req := httptest.NewRequest("GET", "/checkout?mode="+tc.mode, nil)
			shop.order(w, req)
			if w.Code != tc.status {
				t.Fatal(w.Code)
			}
			if w.Code == 400 {
				if len(inv.queue)+len(shop.queue) != 0 {
					t.Fatal("bad requests should not produce spans")
				}
				return
			}
			r, c := <-shop.queue, <-inv.queue
			if len(r.trace) != 32 || r.trace != c.trace || r.span != c.parent || r.parent != "" || c.code != tc.status || r.code != tc.status || !strings.Contains(w.Body.String(), r.trace) {
				t.Fatal("trace context or status lost")
			}
			if tc.mode == "slow" && c.end.Sub(c.start) < 400*time.Millisecond {
				t.Fatal("delay missing")
			}
			for _, v := range c.payloads() {
				b, _ := json.Marshal(v)
				if !strings.Contains(string(b), r.trace) {
					t.Fatal("correlation missing")
				}
			}
		})
	}
	w := httptest.NewRecorder()
	shop.metrics.serve(w, nil)
	for _, want := range []string{"shop_requests_total{code=\"503\"} 1", "shop_duration_seconds_bucket{le=\"+Inf\"} 3", "shop_duration_seconds_count 3"} {
		if !strings.Contains(w.Body.String(), want) {
			t.Fatal(want)
		}
	}
	if strings.Contains(w.Body.String(), "trace_id") {
		t.Fatal("high-cardinality metric label")
	}
}
func TestBadHeader(t *testing.T) {
	for _, s := range []string{"", "bad", "00-" + strings.Repeat("0", 32) + "-0123456789abcdef-01"} {
		id, p := contextIDs(s)
		if len(id) != 32 || id == strings.Repeat("0", 32) || p != "" {
			t.Fatal("unsafe context")
		}
	}
}
func TestBackpressure(t *testing.T) {
	a := &app{role: "inventory", queue: make(chan record, 1)}
	for range 2 {
		a.order(httptest.NewRecorder(), httptest.NewRequest("GET", "/stock", nil))
	}
	if a.metrics.dropped.Load() != 1 {
		t.Fatal("missing drop count")
	}
}
func TestReceiver(t *testing.T) {
	i := &inbox{}
	for _, s := range []string{"firing", "resolved"} {
		raw := fmt.Sprintf(`{"alerts":[{"status":"%s","labels":{"alertname":"CheckoutFastBurn"}},{"status":"firing","labels":{"alertname":"Other"}}]}`, s)
		w := httptest.NewRecorder()
		i.receive(w, httptest.NewRequest("POST", "/notify", strings.NewReader(raw)))
		if w.Code != 200 {
			t.Fatal(w.Code)
		}
	}
	if i.firing != 1 || i.resolved != 1 {
		t.Fatal("wrong alert count")
	}
}
func TestPartialExport(t *testing.T) {
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		fmt.Fprint(w, `{"partialSuccess":{"rejectedSpans":"1"}}`)
	}))
	defer s.Close()
	if send(s.Client(), s.URL, object{}) == nil {
		t.Fatal("partial failures cannot count as success")
	}
}
