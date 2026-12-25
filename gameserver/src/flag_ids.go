package main

import (
	"context"
	"encoding/json"
	"net/http"
	"slices"
	"strconv"
	"sync"
	"time"

	"game/db"
	"game/log"

	"github.com/gorilla/mux"
)

// flagIDTree is service -> team id -> round -> flag id, the shape the players get.
type flagIDTree map[string]map[string]map[string]interface{}

// flagIDsCache holds the flag ids of every round that can still be attacked. The
// filters are applied to it on the fly: caching each combination of them would
// let the players decide how much memory we use.
var flagIDsCache struct {
	sync.Mutex
	data flagIDTree
	json []byte
}

func invalidateFlagIDsCache() {
	flagIDsCache.Lock()
	flagIDsCache.data = nil
	flagIDsCache.json = nil
	flagIDsCache.Unlock()
}

type FlagIDSub struct {
	Token     string      `json:"token"`
	ServiceID string      `json:"serviceId"`
	TeamID    string      `json:"teamId"`
	Round     int         `json:"round"`
	FlagID    interface{} `json:"flagId"`
}

func submitFlagID(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	var sub FlagIDSub
	if err := json.NewDecoder(r.Body).Decode(&sub); err != nil {
		http.Error(w, "Invalid request", http.StatusBadRequest)
		log.Errorf("Error decoding flag_id: %v", err)
		return
	}

	if !validClusterToken(sub.Token) {
		http.Error(w, "Unauthorized", http.StatusUnauthorized)
		return
	}
	if sub.ServiceID == "" || sub.TeamID == "" || sub.FlagID == "" {
		http.Error(w, "Invalid request", http.StatusBadRequest)
		log.Errorf("Error: invalid flag_id submission of team %q on %q", sub.TeamID, sub.ServiceID)
		return
	}

	teamId, err := strconv.Atoi(sub.TeamID)
	if err != nil {
		teamId = extractTeamID(sub.TeamID)
	}
	teamInfo := gs.TeamByID(teamId)
	if teamInfo == nil {
		http.Error(w, "Invalid request", http.StatusBadRequest)
		log.Errorf("Error: invalid team id %v", sub.TeamID)
		return
	}
	team := teamInfo.IP

	associatedFlag := new(db.Flag)
	if err := conn.NewSelect().Model(associatedFlag).Where("team = ? and round = ? and service = ?", team, sub.Round, sub.ServiceID).Scan(ctx); err != nil {
		http.Error(w, "Invalid request", http.StatusBadRequest)
		log.Errorf("Error: invalid flag_id submission: %v", err)
		return
	}

	if _, err := conn.NewUpdate().Model(associatedFlag).Set("external_flag_id = ?", db.FlagIdWrapper{K: sub.FlagID}).WherePK().Exec(ctx); err != nil {
		http.Error(w, "Internal server error", http.StatusInternalServerError)
		log.Criticalf("Error updating flag_id: %v", err)
		return
	}

	invalidateFlagIDsCache()

	log.Debugf("Received flag_id %v from %v:%v (%v) in round %v",
		sub.FlagID, sub.TeamID, team, sub.ServiceID, sub.Round)
}

// attackableFlagIDs returns the cached tree together with its JSON rendering. The
// tree is shared: it must not be modified.
func attackableFlagIDs(ctx context.Context, currentRound int) (flagIDTree, []byte, error) {
	flagIDsCache.Lock()
	defer flagIDsCache.Unlock()
	if flagIDsCache.json != nil {
		return flagIDsCache.data, flagIDsCache.json, nil
	}

	flags := make([]db.Flag, 0)
	if err := conn.NewSelect().Model(&flags).
		Where("? - round < ? AND round <= ?", currentRound, gs.Settings().FlagExpireTicks, currentRound).
		Scan(ctx); err != nil {
		return nil, nil, err
	}
	tree := make(flagIDTree)
	for _, flag := range flags {
		if flag.ExternalFlagId.K == nil {
			continue
		}
		team := strconv.Itoa(extractTeamID(flag.Team))
		if tree[flag.Service] == nil {
			tree[flag.Service] = make(map[string]map[string]interface{})
		}
		if tree[flag.Service][team] == nil {
			tree[flag.Service][team] = make(map[string]interface{})
		}
		tree[flag.Service][team][strconv.FormatUint(uint64(flag.Round), 10)] = flag.ExternalFlagId.K
	}

	rendered, err := json.Marshal(tree)
	if err != nil {
		return nil, nil, err
	}
	flagIDsCache.data = tree
	flagIDsCache.json = rendered
	return tree, rendered, nil
}

// filter keeps the entries matching every non empty argument. Services and teams
// that match stay there even when nothing is left inside them.
func (tree flagIDTree) filter(service, team, round string) flagIDTree {
	result := make(flagIDTree)
	for serviceName, teams := range tree {
		if service != "" && serviceName != service {
			continue
		}
		result[serviceName] = make(map[string]map[string]interface{})
		for teamID, rounds := range teams {
			if team != "" && teamID != team {
				continue
			}
			if round != "" {
				all := rounds
				rounds = make(map[string]interface{})
				if flagID, ok := all[round]; ok {
					rounds[round] = flagID
				}
			}
			result[serviceName][teamID] = rounds
		}
	}
	return result
}

func retrieveFlagIDs(w http.ResponseWriter, r *http.Request) {
	query := r.URL.Query()
	service, team, round := "", "", ""

	if query.Has("service") {
		service = query.Get("service")
		if !slices.Contains(gs.ServiceNames(), service) {
			http.Error(w, "Invalid service", http.StatusBadRequest)
			return
		}
	}
	if query.Has("team") {
		id, err := strconv.Atoi(query.Get("team"))
		if err != nil || gs.TeamByID(id) == nil {
			http.Error(w, "Invalid team", http.StatusBadRequest)
			return
		}
		team = strconv.Itoa(id)
	}
	if query.Has("round") {
		number, err := strconv.Atoi(query.Get("round"))
		if err != nil {
			http.Error(w, "Invalid round", http.StatusBadRequest)
			return
		}
		round = strconv.Itoa(number)
	}

	tree, rendered, err := attackableFlagIDs(r.Context(), db.GetExposedRound())
	if err != nil {
		http.Error(w, "Internal server error", http.StatusInternalServerError)
		log.Errorf("Error fetching flag_ids: %v", err)
		return
	}
	if service == "" && team == "" && round == "" {
		w.Header().Set("Content-Type", "application/json")
		w.Write(rendered)
		return
	}
	writeJSON(w, tree.filter(service, team, round))
}

func serveFlagIDs() {
	router := mux.NewRouter()

	router.HandleFunc("/postFlagId", submitFlagID).Methods("POST")
	router.HandleFunc("/flagIds", retrieveFlagIDs).Methods("GET")
	// Shared checker scratch space, used by checklib instead of the local
	// `flag_ids/` directory: with distributed checkers PUT_FLAG and GET_FLAG of
	// the same flag can run on two different machines.
	router.HandleFunc("/flagData", storeFlagData).Methods("POST")
	router.HandleFunc("/flagData", loadFlagData).Methods("GET")

	log.Noticef("Starting flag_ids server on :8081")

	srv := &http.Server{
		Handler:      compressMiddleware(router),
		Addr:         "0.0.0.0:8081",
		WriteTimeout: 30 * time.Second,
		ReadTimeout:  30 * time.Second,
	}

	log.Fatal(srv.ListenAndServe())
}

// ----------------------------------------------------------------------------
// checker scratch space
// ----------------------------------------------------------------------------

type flagDataRequest struct {
	Token string      `json:"token"`
	Flag  string      `json:"flag"`
	Data  interface{} `json:"data"`
}

func storeFlagData(w http.ResponseWriter, r *http.Request) {
	var req flagDataRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		http.Error(w, "Invalid request", http.StatusBadRequest)
		return
	}
	if !validClusterToken(req.Token) || req.Flag == "" {
		http.Error(w, "Unauthorized", http.StatusUnauthorized)
		return
	}
	res, err := conn.NewUpdate().Model((*db.Flag)(nil)).
		Set("checker_data = ?", db.FlagIdWrapper{K: req.Data}).
		Where("id = ?", req.Flag).Exec(r.Context())
	if err != nil {
		http.Error(w, "Internal server error", http.StatusInternalServerError)
		log.Criticalf("Error storing checker data: %v", err)
		return
	}
	if affected, _ := res.RowsAffected(); affected == 0 {
		http.Error(w, "Unknown flag", http.StatusNotFound)
		return
	}
	w.WriteHeader(http.StatusOK)
}

func loadFlagData(w http.ResponseWriter, r *http.Request) {
	query := r.URL.Query()
	if !validClusterToken(query.Get("token")) {
		http.Error(w, "Unauthorized", http.StatusUnauthorized)
		return
	}
	flag := query.Get("flag")
	if flag == "" {
		http.Error(w, "Invalid request", http.StatusBadRequest)
		return
	}
	row := new(db.Flag)
	if err := conn.NewSelect().Model(row).Column("checker_data").Where("id = ?", flag).Scan(r.Context()); err != nil {
		http.Error(w, "Unknown flag", http.StatusNotFound)
		return
	}
	writeJSON(w, map[string]interface{}{"data": row.CheckerData.K})
}
