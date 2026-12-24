package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"database/sql"
	"math/big"
	mathrand "math/rand/v2"
	"net"
	"sort"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"game/db"
	"game/log"

	"github.com/uptrace/bun"
)

const flagLen = 32

const (
	OK       = 101
	DOWN     = 104
	ERROR    = 110
	KILLED   = -1
	CRITICAL = 1337
	// NOT_CHECKED marks a check that never ran: there was nothing to verify,
	// which is not the same as a check that ran and passed. It counts as up
	// for the SLA, but the scoreboard draws it grey instead of green.
	NOT_CHECKED = 100
)

const (
	CHECK_SLA = "CHECK_SLA"
	PUT_FLAG  = "PUT_FLAG"
	GET_FLAG  = "GET_FLAG"
)

// randomString draws from crypto/rand on purpose: math/rand only has 2^31
// distinct seeds, so a team could recover it from its own flags and predict
// everybody else's.
func randomString(alphabet string, length int) string {
	limit := big.NewInt(int64(len(alphabet)))
	out := make([]byte, length)
	for i := range out {
		index, err := rand.Int(rand.Reader, limit)
		if err != nil {
			log.Panicf("Error reading random data: %v", err)
		}
		out[i] = alphabet[index.Int64()]
	}
	return string(out)
}

func genFlag() string {
	return randomString("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", flagLen-1) + "="
}

func randomOffset(window time.Duration) time.Duration {
	if window <= 0 {
		return 0
	}
	return time.Duration(mathrand.Int64N(int64(window)))
}

func genCheckFlag(team string, service string, round uint) string {
	ctx := context.Background()
	for {
		flag := genFlag()
		_, err := conn.NewInsert().Model(&db.Flag{
			ID:      flag,
			Team:    team,
			Round:   round,
			Service: service,
		}).Exec(ctx)
		if err != nil {
			if strings.Contains(strings.ToLower(err.Error()), "duplicate") {
				log.Debugf("DUPLICATE FLAG %v -> %+v", flag, team)
			} else {
				log.Criticalf("Error inserting flag %v:%v on %v: %v", team, flag, service, err)
				return flag
			}
		} else {
			log.Debugf("NEW FLAG %v -> %+v", flag, team)
			return flag
		}
	}
}

// nextRound is the first round that has not started yet. The loop owns it; the
// admin panel reads it to change the length of a tick from that round on.
var nextRound atomic.Int64

// calcRoundStartTime reads the start time and the tick length from one snapshot:
// the two change together when the length of a tick is edited mid-game.
func calcRoundStartTime(round uint) time.Time {
	settings := gs.Settings()
	return settings.startTime().Add(settings.roundLen() * time.Duration(round))
}

// clockForTick is the start time that keeps the next round where it is now once
// every tick lasts newLen. Without it the past rounds would be stretched or
// shrunk too, and the current one would land hours away.
func clockForTick(settings Settings, newLen time.Duration, next int64) time.Time {
	return settings.startTime().Add((settings.roundLen() - newLen) * time.Duration(next))
}

// waitUntil sleeps in slices: the organizers can move the clock (a pause, a
// different tick length) while we are waiting, and we must notice.
func waitUntil(moment func() time.Time) {
	for {
		left := time.Until(moment())
		if left <= 0 {
			return
		}
		time.Sleep(min(left, time.Second))
	}
}

func waitForRound(round uint) {
	waitUntil(func() time.Time { return calcRoundStartTime(round) })
}

func waitForGraceTime() {
	waitUntil(func() time.Time { return gs.StartTime().Add(-gs.GraceDuration()) })
}

// waitWhilePaused blocks while the organizers keep the game paused and shifts
// the game clock forward by the paused duration on resume, so that the round
// numbering stays coherent with the wall clock.
//
// The moment the pause began is stored: a server restarted during a pause would
// otherwise count the paused time as rounds that were played.
func waitWhilePaused() {
	pausedAt := settingTime(setPausedAt, nil)
	if pausedAt == nil {
		if !gs.Settings().GamePaused {
			return
		}
		now := time.Now()
		pausedAt = &now
		writeSetting(setPausedAt, timeToSetting(pausedAt))
	}
	log.Warningf("Game paused by the organizers")
	for gs.Settings().GamePaused {
		time.Sleep(time.Second)
	}
	elapsed := time.Since(*pausedAt)
	shiftGameClock(elapsed)
	writeSetting(setPausedAt, "")
	log.Warningf("Game resumed, clock shifted by %v", elapsed.Truncate(time.Second))
}

func shiftGameClock(delta time.Duration) {
	newStart := gs.StartTime().Add(delta)
	db.SetStartTime(newStart)
	if end := gs.EndTime(); end != nil {
		newEnd := end.Add(delta)
		writeSetting(setEndTime, newEnd.Format(time.RFC3339))
	}
	if freeze := gs.Settings().ScoreboardFreezeAt; freeze != nil {
		newFreeze := freeze.Add(delta)
		writeSetting(setFreezeAt, newFreeze.Format(time.RFC3339))
	}
	ReloadState()
	invalidateAllCaches()
}

// calcSLA returns the ratio of rounds the service was fully up. The rounds in
// which it was not checked at all (a service disabled by the organizers) and
// the ones lost to an error of ours do not count.
//
// It takes the database handle explicitly because it is called from inside the
// transaction that just inserted the status of the current round: using the
// pool instead would not see that row and the SLA would lag one round behind.
func calcSLA(dbc bun.IDB, ctx context.Context, team string, service string) (sla float64, totSla uint, upSla uint, err error) {
	if err := dbc.NewSelect().Model((*db.StatusHistory)(nil)).
		ColumnExpr("count(*) FILTER (WHERE put_flag_status <> ? AND get_flag_status <> ? AND check_status NOT IN (?, ?))",
			CRITICAL, CRITICAL, CRITICAL, NOT_CHECKED).
		ColumnExpr("count(*) FILTER (WHERE put_flag_status = ? AND check_status = ? AND get_flag_status IN (?, ?))",
			OK, OK, OK, NOT_CHECKED).
		Where("team = ? AND service = ?", team, service).
		Scan(ctx, &totSla, &upSla); err != nil {
		log.Errorf("Error fetching sla status: %v", err)
		return 0.0, 0, 0, err
	}
	if totSla == 0 {
		return 1.0, 0, 0, nil
	}
	return float64(upSla) / float64(totSla), totSla, upSla, nil
}

type teamMapping struct {
	ID    int
	IP    string
	NetIP net.IP
}

func sortedTeamMappings() []teamMapping {
	teams := gs.Teams()
	mappings := make([]teamMapping, 0, len(teams))
	for _, team := range teams {
		mappings = append(mappings, teamMapping{
			ID:    team.ID,
			IP:    team.IP,
			NetIP: net.ParseIP(team.IP),
		})
	}
	sort.Slice(mappings, func(i, j int) bool {
		return bytes.Compare(mappings[i].NetIP, mappings[j].NetIP) < 0
	})
	return mappings
}

// runServiceRound submits every checker job of one (team, service) pair and
// writes the resulting status row once the round is over.
func runServiceRound(tm teamMapping, service string, currentRound uint, roundDeadline time.Time, wg *sync.WaitGroup) {
	defer wg.Done()

	settings := gs.Settings()
	ctx := context.Background()

	validFlags := make([]db.Flag, 0)
	if err := conn.NewSelect().Model(&validFlags).
		Where("team = ? and service = ? and ? - round < ?", tm.IP, service, currentRound, settings.FlagExpireTicks).
		Scan(ctx); err != nil {
		log.Errorf("Error fetching valid flags: %v", err)
		return
	}

	newFlag := genCheckFlag(tm.IP, service, currentRound)

	statusData := db.StatusHistory{
		Team:    tm.IP,
		Service: service,
		Round:   currentRound,
		// Defaults for a GET_FLAG that may never run (first rounds).
		GetFlagStatus:  NOT_CHECKED,
		GetFlagMessage: "There was no flag to check",
		GetFlagAt:      time.Now(),
	}

	// Spread the checks over the round, leaving room for the checker timeout.
	checkerTimeout := gs.CheckerTimeout()
	window := time.Until(roundDeadline) - checkerTimeout - 5*time.Second
	if window < 0 {
		window = 0
	}

	type pending struct {
		action string
		ch     chan JobResult
	}
	waiting := make([]pending, 0, len(validFlags)+2)

	submit := func(action string, flag string) {
		job := &Job{
			Round:     currentRound,
			TeamID:    tm.ID,
			TeamIP:    tm.IP,
			Service:   service,
			Action:    action,
			Flag:      flag,
			Timeout:   int64(checkerTimeout / time.Second),
			NotBefore: time.Now().Add(randomOffset(window)),
			Deadline:  roundDeadline,
		}
		waiting = append(waiting, pending{action: action, ch: dispatcher.Submit(job)})
	}

	submit(PUT_FLAG, newFlag)
	submit(CHECK_SLA, "")
	for _, flag := range validFlags {
		submit(GET_FLAG, flag.ID)
	}

	var lock sync.Mutex
	var jobsWg sync.WaitGroup
	jobsWg.Add(len(waiting))
	for _, p := range waiting {
		go func(p pending) {
			defer jobsWg.Done()
			var res JobResult
			select {
			case res = <-p.ch:
			case <-time.After(time.Until(roundDeadline) + 10*time.Second):
				res = JobResult{Status: KILLED, Message: "Checker never reported back"}
			}

			lock.Lock()
			defer lock.Unlock()
			switch p.action {
			case PUT_FLAG:
				statusData.PutFlagStatus = res.Status
				statusData.PutFlagMessage = res.Message
				statusData.PutFlagAt = time.Now()
				if res.Status != OK {
					// The flag never made it into the service: forget about it.
					if _, err := conn.NewDelete().Model(&db.Flag{}).Where("id = ?", newFlag).Exec(ctx); err != nil {
						log.Criticalf("Error deleting flag of %v on %v: %v", tm.IP, service, err)
					}
				}
			case GET_FLAG:
				// Overwrite the "nothing to check" default, then keep the
				// first failure.
				if statusData.GetFlagStatus == NOT_CHECKED || statusData.GetFlagStatus == OK {
					statusData.GetFlagStatus = res.Status
					statusData.GetFlagMessage = res.Message
					statusData.GetFlagAt = time.Now()
				}
			case CHECK_SLA:
				statusData.CheckStatus = res.Status
				statusData.CheckMessage = res.Message
				statusData.CheckdAt = time.Now()
			}
		}(p)
	}

	jobsWg.Wait()
	// Only when the round is over, so that the flags submitted until its very
	// last second are part of the score it publishes.
	waitForRound(currentRound + 1)
	storeServiceRound(&statusData)
}

// skipServiceRound writes the status row of a service nobody checked. The
// scoreboard is built out of these rows: without one, a service the organizers
// turned off would vanish from it together with the points scored on it.
func skipServiceRound(tm teamMapping, service string, currentRound uint, wg *sync.WaitGroup) {
	defer wg.Done()
	seen, err := conn.NewSelect().Model((*db.StatusHistory)(nil)).
		Where("team = ? AND service = ?", tm.IP, service).Exists(context.Background())
	if err != nil {
		log.Errorf("Error looking for the history of %v: %v", service, err)
		return
	}
	if !seen {
		return // never part of the game: it must not add its initial score
	}

	const message = "The service is not being checked"
	now := time.Now()
	waitForRound(currentRound + 1)
	storeServiceRound(&db.StatusHistory{
		Team:           tm.IP,
		Service:        service,
		Round:          currentRound,
		PutFlagStatus:  NOT_CHECKED,
		PutFlagMessage: message,
		PutFlagAt:      now,
		GetFlagStatus:  NOT_CHECKED,
		GetFlagMessage: message,
		GetFlagAt:      now,
		CheckStatus:    NOT_CHECKED,
		CheckMessage:   message,
		CheckdAt:       now,
	})
}

// storeServiceRound completes a status row with the SLA and the score reached so
// far and writes it.
func storeServiceRound(status *db.StatusHistory) {
	team, service := status.Team, status.Service
	err := conn.RunInTx(context.Background(), nil, func(ctx context.Context, tx bun.Tx) error {
		if _, err := tx.NewInsert().Model(status).Exec(ctx); err != nil {
			log.Criticalf("Error inserting sla status %v on %v: %v", team, service, err)
			return err
		}
		var err error
		if status.Sla, status.SlaTotTimes, status.SlaUpTimes, err = calcSLA(tx, ctx, team, service); err != nil {
			return err
		}
		if err := tx.NewSelect().ColumnExpr("score, offense, defense").Model((*db.ServiceScore)(nil)).
			Where("team = ? and service = ?", team, service).
			Scan(ctx, &status.Score, &status.OffensePoints, &status.DefensePoints); err != nil {
			log.Criticalf("Error fetching score %v on %v: %v", team, service, err)
			return err
		}
		if err := tx.NewSelect().Model((*db.FlagSubmission)(nil)).ColumnExpr("count(*)").
			Join("JOIN flags flag ON flag.id = submit.flag_id").
			Where("submit.team = ? and flag.service = ?", team, service).
			Scan(ctx, &status.StolenFlags); err != nil && err != sql.ErrNoRows {
			log.Errorf("Error fetching stolen flags: %v", err)
			return err
		}
		if err := tx.NewSelect().Model((*db.FlagSubmission)(nil)).ColumnExpr("count(*)").
			Join("JOIN flags flag ON flag.id = submit.flag_id").
			Where("flag.team = ? and flag.service = ?", team, service).
			Scan(ctx, &status.LostFlags); err != nil && err != sql.ErrNoRows {
			log.Errorf("Error fetching lost flags: %v", err)
			return err
		}
		if _, err := tx.NewUpdate().Model(status).
			Where("team = ? and service = ? and round = ?", team, service, status.Round).
			Exec(ctx); err != nil {
			log.Criticalf("Error updating sla status %v on %v: %v", team, service, err)
			return err
		}
		return nil
	})
	if err != nil {
		log.Criticalf("Error storing status %v on %v: %v", team, service, err)
	}
}

// checkerRoutine plays the game until it ends, and picks it up again if the
// organizers move the end further away afterwards.
func checkerRoutine() {
	for {
		playGame()
		for gs.GameEnded() {
			time.Sleep(time.Second)
		}
		log.Warningf("The end of the game was moved, resuming")
	}
}

// deleteUnpublishedRounds drops what a round interrupted by a restart left
// behind: its flags were never verified and its statuses are half written.
func deleteUnpublishedRounds() {
	lastRoundExposed := db.GetExposedRound()
	for _, model := range []interface{}{(*db.Flag)(nil), (*db.StatusHistory)(nil)} {
		if _, err := conn.NewDelete().Model(model).Where("round > ?", lastRoundExposed).Exec(context.Background()); err != nil {
			log.Criticalf("Error deleting the data after round %v: %v", lastRoundExposed, err)
		}
	}
}

// enterGame brings the network to the state the clock asks for and returns the
// first round to play, once it is time to play it.
func enterGame() uint {
	exposed := db.GetExposedRound()

	if exposed < 0 && time.Now().Before(gs.StartTime()) {
		waitForGraceTime()
		log.Infof("Game in grace period!")
		if err := CtfRouteLock(); err != nil {
			log.Errorf("Error locking routes: %v", err)
		}
		waitForRound(0)
		if err := CtfRouteUnlock(); err != nil {
			log.Errorf("Error unlocking routes: %v", err)
		}
		return 0
	}

	log.Infof("Game already started!")
	if err := CtfRouteUnlock(); err != nil {
		log.Errorf("Error unlocking routes: %v", err)
	}
	waitWhilePaused()
	deleteUnpublishedRounds()

	round := uint(exposed + 1)
	if elapsed := time.Since(gs.StartTime()) / gs.RoundLen(); elapsed > 0 {
		// Whatever is left of the round in progress is too short to be fair.
		// Round 0 is the exception: a game without a start time begins the
		// moment the server boots.
		round = max(round, uint(elapsed)+1)
	}
	nextRound.Store(int64(round))
	waitForRound(round)
	return round
}

func playGame() {
	endGame := func() {
		log.Infof("Game ended")
		if err := CtfRouteLock(); err != nil {
			log.Errorf("Error locking routes: %v", err)
		}
	}
	if gs.GameEnded() {
		endGame()
		return
	}

	currentRound := enterGame()
	log.Infof("Starting checker loop with round %v", currentRound)

	for {
		waitWhilePaused()

		if gs.GameEnded() {
			endGame()
			return
		}

		applyScheduledFreeze()

		nextRound.Store(int64(currentRound) + 1)
		roundDeadline := calcRoundStartTime(currentRound + 1)
		teams := sortedTeamMappings()
		services := gs.Services()
		checked := 0
		for _, service := range services {
			if service.checked() {
				checked++
			}
		}

		if len(teams) == 0 || checked == 0 {
			log.Warningf("Nothing to check on round %v (%d teams, %d services)", currentRound, len(teams), checked)
		}

		log.Infof("Round %v: checking %d boxes over %d workers (%d slots)",
			currentRound, len(teams)*checked, len(registry.List()), registry.Capacity())

		var wg sync.WaitGroup
		wg.Add(len(teams) * len(services))
		for _, tm := range teams {
			for _, service := range services {
				if service.checked() {
					go runServiceRound(tm, service.Name, currentRound, roundDeadline, &wg)
				} else {
					go skipServiceRound(tm, service.Name, currentRound, &wg)
				}
			}
		}

		wg.Wait()
		waitForRound(currentRound + 1)
		currentRound++
		db.SetExposedRound(int64(currentRound - 1))
		pruneJobs(currentRound, 5)

		invalidateAllCaches()
	}
}

// applyScheduledFreeze flips the scoreboard into frozen mode when the planned
// freeze time is reached.
func applyScheduledFreeze() {
	settings := gs.Settings()
	if settings.ScoreboardFrozen || settings.ScoreboardFreezeAt == nil {
		return
	}
	if time.Now().Before(*settings.ScoreboardFreezeAt) {
		return
	}
	freezeRound := max(db.GetExposedRound(), 0)
	gs.SetScoreboardFreeze(true, freezeRound)
	auditLog("system", "scoreboard.freeze", "", "scheduled freeze at round "+strconv.Itoa(freezeRound))
	log.Warningf("Scoreboard frozen at round %v", freezeRound)
}
