package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net/http"
	"strings"
	"sync"
	"time"

	"game/db"
	"game/log"

	"github.com/gorilla/mux"
	"github.com/uptrace/bun"
)

type SubResp struct {
	Msg    string `json:"msg"`
	Flag   string `json:"flag"`
	Status string `json:"status"`
	// Reason is the machine readable version of Msg, for the admin panel.
	// Deliberately kept out of the players' API.
	Reason string `json:"-"`
}

// Reasons a submission ended the way it did.
const (
	reasonAccepted  = "accepted"
	reasonInvalid   = "invalid"
	reasonNop       = "nop"
	reasonBanned    = "banned"
	reasonOwn       = "own"
	reasonExpired   = "expired"
	reasonDuplicate = "duplicate"
	reasonError     = "error"
	reasonRateLimit = "rate-limited"
)

// submitterState serialises the requests of one team, so that it cannot race
// itself, and remembers when it was last served.
type submitterState struct {
	sync.Mutex
	last time.Time
}

var (
	submitters      = make(map[int]*submitterState)
	submittersMutex sync.Mutex
	scoreMutex      sync.Mutex // around the score transaction
)

var scale float64 = 15 * math.Sqrt(5.0)
var norm float64 = math.Log(math.Log(5.0)) / 12.0

func submitterOf(teamID int) *submitterState {
	submittersMutex.Lock()
	defer submittersMutex.Unlock()
	if submitters[teamID] == nil {
		submitters[teamID] = new(submitterState)
	}
	return submitters[teamID]
}

func elaborateFlag(team *TeamState, flag string, resp *SubResp, round uint, settings Settings, ev *db.SubmissionEvent) {
	ctx := context.Background()
	deny := func(reason string, why string) {
		resp.Msg = fmt.Sprintf("[%s] Denied: %s", flag, why)
		resp.Status = "DENIED"
		resp.Reason = reason
	}
	fail := func(err error) {
		log.Errorf("Error submitting flag %v of %v: %v", flag, team.Name, err)
		resp.Msg = fmt.Sprintf("[%s] Error: notify the organizers and retry later", flag)
		resp.Status = "ERROR"
		resp.Reason = reasonError
	}

	info := new(db.Flag)
	err := conn.NewSelect().Model(info).Where("id = ?", strings.Trim(flag, " \n\t\r")).Scan(ctx)
	if errors.Is(err, sql.ErrNoRows) {
		deny(reasonInvalid, "invalid flag")
		return
	}
	if err != nil {
		fail(err)
		return
	}
	ev.Victim = info.Team
	ev.Service = info.Service
	victim := gs.TeamByIP(info.Team)
	if victim != nil {
		ev.VictimID = victim.ID
	}
	if victim == nil || victim.Nop {
		deny(reasonNop, "flag from nop team")
		return
	}
	if victim.GameBanned {
		deny(reasonBanned, "flag from a banned team")
		return
	}
	if info.Team == team.IP {
		deny(reasonOwn, "flag is your own")
		return
	}
	if int64(round)-int64(info.Round) >= settings.FlagExpireTicks {
		deny(reasonExpired, "flag too old")
		return
	}
	duplicate, err := conn.NewSelect().Model((*db.FlagSubmission)(nil)).
		Where("team = ? and flag_id = ?", team.IP, info.ID).Exists(ctx)
	if err != nil {
		fail(err)
		return
	}
	if duplicate {
		deny(reasonDuplicate, "flag already submitted")
		return
	}

	// Score movements are computed in a transaction to keep the two service
	// scores consistent with the submission row.
	scoreMutex.Lock()
	var offensePoints float64
	err = conn.RunInTx(ctx, nil, func(ctx context.Context, tx bun.Tx) error {
		attackerScore := new(db.ServiceScore)
		victimScore := new(db.ServiceScore)
		if err := tx.NewSelect().Model(attackerScore).Where("team = ? and service = ?", team.IP, info.Service).Scan(ctx); err != nil {
			return err
		}
		if err := tx.NewSelect().Model(victimScore).Where("team = ? and service = ?", info.Team, info.Service).Scan(ctx); err != nil {
			return err
		}
		offensePoints = scale / (1 + math.Exp((math.Sqrt(attackerScore.Score)-math.Sqrt(victimScore.Score))*norm))
		defensePoints := min(victimScore.Score, offensePoints)

		if _, err := tx.NewInsert().Model(&db.FlagSubmission{
			FlagID:          info.ID,
			Team:            team.IP,
			Round:           round,
			OffensivePoints: offensePoints,
			DefensivePoints: defensePoints,
		}).Exec(ctx); err != nil {
			return err
		}
		if _, err := tx.NewUpdate().Model(attackerScore).WherePK().Set("score = score + ?", offensePoints).Set("offense = offense + ?", offensePoints).Exec(ctx); err != nil {
			return err
		}
		if _, err := tx.NewUpdate().Model(victimScore).WherePK().Set("score = score - ?", defensePoints).Set("defense = defense - ?", defensePoints).Exec(ctx); err != nil {
			return err
		}
		return nil
	})
	scoreMutex.Unlock()

	if err != nil {
		fail(err)
		return
	}

	resp.Status = "ACCEPTED"
	resp.Reason = reasonAccepted
	ev.Points = offensePoints
	resp.Msg = fmt.Sprintf("[%s] Accepted: %f flag points", flag, offensePoints)
	log.Debugf("Flag %s from %s: %.02f flag points", flag, team.Name, offensePoints)
}

func elaborateFlags(team *TeamState, submittedFlags []string, round uint, settings Settings) []SubResp {
	responses := make([]SubResp, 0, len(submittedFlags))
	for _, flag := range submittedFlags {
		resp := SubResp{
			Flag:   flag,
			Status: "RESUBMIT", // Default status
			Reason: reasonError,
			Msg:    fmt.Sprintf("[%s] Unexpected Error, retry to send later", flag),
		}
		ev := newSubmissionEvent(team, flag, round)
		elaborateFlag(team, flag, &resp, round, settings, ev)
		ev.Status = resp.Status
		ev.Reason = resp.Reason
		recordSubmission(ev)
		responses = append(responses, resp)
	}
	return responses
}

func submitFlags(w http.ResponseWriter, r *http.Request) {
	settings := gs.Settings()

	if gs.GameEnded() {
		http.Error(w, "The game has ended", http.StatusServiceUnavailable)
		return
	}
	if settings.GamePaused {
		http.Error(w, "The game is paused, retry later", http.StatusServiceUnavailable)
		return
	}
	currentTick := db.GetExposedRound()
	if currentTick < 0 {
		http.Error(w, "The game has not started yet", http.StatusServiceUnavailable)
		return
	}

	teamInfo := gs.TeamByToken(r.Header.Get("X-Team-Token"))
	if teamInfo == nil || teamInfo.Nop {
		http.Error(w, "Missing or invalid X-Team-Token", http.StatusUnauthorized)
		return
	}
	if teamInfo.GameBanned {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusForbidden)
		if err := json.NewEncoder(w).Encode([]SubResp{{
			Status: "DENIED",
			Msg:    "Your team is banned from flag submission: " + teamInfo.BanReason,
		}}); err != nil {
			log.Debugf("Error encoding ban response: %v", err)
		}
		return
	}

	submitter := submitterOf(teamInfo.ID)
	submitter.Lock()
	defer submitter.Unlock()

	if settings.SubmissionTimeout != nil {
		limit := time.Duration(*settings.SubmissionTimeout * float64(time.Second))
		if time.Since(submitter.last) < limit {
			log.Debugf("Submission limit reached for team %s", teamInfo.IP)
			ev := newSubmissionEvent(teamInfo, "", uint(currentTick))
			ev.Status = "DENIED"
			ev.Reason = reasonRateLimit
			recordSubmission(ev)
			http.Error(w, "Too many requests, slow down", http.StatusTooManyRequests)
			return
		}
		submitter.last = time.Now()
	}

	// Room for far more than a flag per entry, not for filling our memory.
	body := http.MaxBytesReader(w, r.Body, 1<<20+int64(settings.MaxFlagsPerRequest)*128)
	var submittedFlags []string
	if err := json.NewDecoder(body).Decode(&submittedFlags); err != nil {
		http.Error(w, "The body must be a JSON list of flags", http.StatusBadRequest)
		return
	}

	submittedFlags = submittedFlags[:min(len(submittedFlags), settings.MaxFlagsPerRequest)]
	responses := elaborateFlags(teamInfo, submittedFlags, uint(currentTick), settings)

	writeJSON(w, responses)
}

func serveSubmission() {
	router := mux.NewRouter()
	router.HandleFunc("/flags", submitFlags).Methods("PUT")

	log.Noticef("Starting flag submission server on :8080")

	srv := &http.Server{
		Handler:      compressMiddleware(router),
		Addr:         "0.0.0.0:8080",
		WriteTimeout: 30 * time.Second,
		ReadTimeout:  30 * time.Second,
	}

	log.Fatal(srv.ListenAndServe())
}
