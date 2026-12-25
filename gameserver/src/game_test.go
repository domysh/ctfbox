package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
	"time"

	"game/db"
)

// Changing the length of a tick applies from the next round on: that round has
// to start exactly when it was going to.
func TestClockForTickKeepsTheNextRound(t *testing.T) {
	start := time.Date(2025, 1, 1, 10, 0, 0, 0, time.UTC)
	settings := Settings{StartTime: &start, TickTime: 120}
	const next = 101
	want := start.Add(next * 120 * time.Second)

	for _, tick := range []int64{30, 60, 120, 300} {
		length := time.Duration(tick) * time.Second
		moved := clockForTick(settings, length, next)
		if got := moved.Add(next * length); !got.Equal(want) {
			t.Errorf("tick %ds: round %d starts at %v, want %v", tick, next, got, want)
		}
	}
	if moved := clockForTick(settings, time.Minute, 0); !moved.Equal(start) {
		t.Errorf("before the first round the start must not move, got %v", moved)
	}
}

func TestFlagIDTreeFilter(t *testing.T) {
	tree := flagIDTree{
		"Notes": {"1": {"4": "a", "5": "b"}, "2": {"5": "c"}},
		"Shop":  {"1": {"4": "d"}},
	}
	for _, tc := range []struct{ service, team, round, want string }{
		{"", "", "", `{"Notes":{"1":{"4":"a","5":"b"},"2":{"5":"c"}},"Shop":{"1":{"4":"d"}}}`},
		{"Notes", "", "", `{"Notes":{"1":{"4":"a","5":"b"},"2":{"5":"c"}}}`},
		{"Notes", "2", "", `{"Notes":{"2":{"5":"c"}}}`},
		{"Notes", "", "4", `{"Notes":{"1":{"4":"a"},"2":{}}}`},
		{"Shop", "1", "9", `{"Shop":{"1":{}}}`},
		{"Shop", "7", "", `{"Shop":{}}`},
	} {
		got, err := json.Marshal(tree.filter(tc.service, tc.team, tc.round))
		if err != nil {
			t.Fatal(err)
		}
		if string(got) != tc.want {
			t.Errorf("filter(%q, %q, %q) = %s, want %s", tc.service, tc.team, tc.round, got, tc.want)
		}
	}
	if len(tree["Notes"]["1"]) != 2 {
		t.Error("filtering modified the shared tree")
	}
}

// While the scoreboard is frozen a service born after the freeze has no frozen
// row: showing the live one would leak its score.
func TestFrozenScoreboardHidesNewServices(t *testing.T) {
	live := map[string]*db.StatusHistory{
		"New": {Service: "New", Score: 5400, Sla: 1, StolenFlags: 3, CheckStatus: OK},
	}
	row := buildTeamRound("10.60.1.1", live, nil, nil, nil)
	if len(row.Services) != 1 || row.Services[0].SlaCheck != OK || row.Services[0].Sla != 1 {
		t.Fatalf("the live status must stay visible: %+v", row)
	}
	if row.Score != 0 || row.Services[0].Score != 0 || row.Services[0].StolenFlags != 0 {
		t.Errorf("the live score leaked: %+v", row)
	}
}

func TestForeignOrigin(t *testing.T) {
	conf = &Config{}
	for origin, foreign := range map[string]bool{
		"":                       false, // curl
		"http://10.10.0.1":       false,
		"http://evil.example":    true,
		"https://10.10.0.1:8443": true,
		"null":                   true,
	} {
		request := httptest.NewRequest("POST", "http://10.10.0.1/api/admin/reload", nil)
		if origin != "" {
			request.Header.Set("Origin", origin)
		}
		if got := foreignOrigin(request); got != foreign {
			t.Errorf("foreignOrigin(%q) = %v, want %v", origin, got, foreign)
		}
	}
}

// An exit status is one byte: the 1337 of a checker that could not do its job
// arrives as 57, and must not be scored against the team.
func TestCheckerExitStatus(t *testing.T) {
	conf = &Config{}
	root := t.TempDir()
	for _, dir := range []string{"src", "checkers/Notes"} {
		if err := os.MkdirAll(filepath.Join(root, dir), 0o755); err != nil {
			t.Fatal(err)
		}
	}
	before, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	if err := os.Chdir(filepath.Join(root, "src")); err != nil {
		t.Fatal(err)
	}
	defer os.Chdir(before)

	for exit, want := range map[int]int{101: OK, 104: DOWN, 110: ERROR, 1337: CRITICAL, 1: ERROR, 0: CRITICAL} {
		script := fmt.Sprintf("import sys; print('message'); sys.exit(%d)", exit)
		if err := os.WriteFile(filepath.Join(root, "checkers/Notes/checker.py"), []byte(script), 0o644); err != nil {
			t.Fatal(err)
		}
		if got, _ := runChecker(&Job{Service: "Notes", Action: CHECK_SLA}, context.Background()); got != want {
			t.Errorf("exit(%d) = %d, want %d", exit, got, want)
		}
	}
}
