package main

import (
	"crypto/subtle"
	"encoding/json"
	"net/http"
	"sort"
	"strconv"
	"sync"
	"time"

	"game/db"
	"game/log"

	"github.com/gorilla/mux"
)

// WorkerRegistration is what a worker declares when it joins the cluster.
type WorkerRegistration struct {
	ID       string `json:"id"`
	Name     string `json:"name"`
	Address  string `json:"address"`
	Capacity int    `json:"capacity"`
	Embedded bool   `json:"embedded"`
	Version  string `json:"version"`
}

type WorkerView struct {
	WorkerRegistration
	Running   int       `json:"running"`
	Completed int64     `json:"completed"`
	Failed    int64     `json:"failed"`
	LastSeen  time.Time `json:"last_seen"`
	Alive     bool      `json:"alive"`
}

type workerEntry struct {
	reg       WorkerRegistration
	running   int
	completed int64
	failed    int64
	lastSeen  time.Time
}

// alive is always true for the embedded worker: it is this very process.
func (e *workerEntry) alive() bool {
	return e.reg.Embedded || time.Since(e.lastSeen) < workerStaleAfter
}

type WorkerRegistry struct {
	mu      sync.RWMutex
	workers map[string]*workerEntry
	counter int
}

var registry = &WorkerRegistry{workers: make(map[string]*workerEntry)}

const workerStaleAfter = 30 * time.Second

func (r *WorkerRegistry) Register(reg *WorkerRegistration) string {
	r.mu.Lock()
	defer r.mu.Unlock()
	if reg.ID == "" {
		r.counter++
		reg.ID = "w" + time.Now().Format("150405") + "-" + strconv.Itoa(r.counter)
	}
	// A worker that restarts says hello with a fresh id; without this the
	// panel would slowly fill up with the ghosts of its previous lives.
	for id, existing := range r.workers {
		if id != reg.ID && existing.reg.Name == reg.Name {
			delete(r.workers, id)
		}
	}
	entry, ok := r.workers[reg.ID]
	if !ok {
		entry = &workerEntry{}
		r.workers[reg.ID] = entry
	}
	entry.reg = *reg
	entry.lastSeen = time.Now()
	return reg.ID
}

func (r *WorkerRegistry) SetRunning(id string, running int) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if entry, ok := r.workers[id]; ok {
		entry.running = running
		entry.lastSeen = time.Now()
	}
}

func (r *WorkerRegistry) Completed(id string, status int) {
	r.mu.Lock()
	defer r.mu.Unlock()
	entry, ok := r.workers[id]
	if !ok {
		return
	}
	entry.completed++
	if status == CRITICAL || status == KILLED {
		entry.failed++
	}
	entry.lastSeen = time.Now()
}

func (r *WorkerRegistry) Touch(id string) bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	entry, ok := r.workers[id]
	if !ok {
		return false
	}
	entry.lastSeen = time.Now()
	return true
}

// Remove forgets a remote worker. The embedded one cannot go anywhere: dropping
// it would only hide it, since it never says hello again.
func (r *WorkerRegistry) Remove(id string) bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	entry, ok := r.workers[id]
	if !ok || entry.reg.Embedded {
		return false
	}
	delete(r.workers, id)
	return true
}

func (r *WorkerRegistry) List() []WorkerView {
	r.mu.RLock()
	defer r.mu.RUnlock()
	out := make([]WorkerView, 0, len(r.workers))
	for _, entry := range r.workers {
		view := WorkerView{
			WorkerRegistration: entry.reg,
			Running:            entry.running,
			Completed:          entry.completed,
			Failed:             entry.failed,
			LastSeen:           entry.lastSeen,
			Alive:              entry.alive(),
		}
		if entry.reg.Embedded {
			view.LastSeen = time.Now()
		}
		out = append(out, view)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Name < out[j].Name })
	return out
}

// NameOf resolves a worker id to the node name a human recognises. Falls back
// to the id, which is all there is left once a worker is gone.
func (r *WorkerRegistry) NameOf(id string) string {
	r.mu.RLock()
	defer r.mu.RUnlock()
	if entry, ok := r.workers[id]; ok && entry.reg.Name != "" {
		return entry.reg.Name
	}
	return id
}

// LiveNames are the names of the workers currently checking in.
func (r *WorkerRegistry) LiveNames() map[string]bool {
	r.mu.RLock()
	defer r.mu.RUnlock()
	out := make(map[string]bool, len(r.workers))
	for _, entry := range r.workers {
		if entry.alive() {
			out[entry.reg.Name] = true
		}
	}
	return out
}

// Capacity is the total number of checks the cluster can run in parallel.
func (r *WorkerRegistry) Capacity() int {
	r.mu.RLock()
	defer r.mu.RUnlock()
	total := 0
	for _, entry := range r.workers {
		if entry.alive() {
			total += entry.reg.Capacity
		}
	}
	return total
}

// ----------------------------------------------------------------------------
// cluster HTTP API (internal, never exposed to players)
// ----------------------------------------------------------------------------

// validClusterToken fails closed: without a token in config.json nobody gets in,
// rather than everybody.
func validClusterToken(token string) bool {
	return conf.Token != "" && subtle.ConstantTimeCompare([]byte(token), []byte(conf.Token)) == 1
}

func handleWorkerHello(w http.ResponseWriter, r *http.Request) {
	var req workerHelloRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil || !validClusterToken(req.Token) {
		http.Error(w, "Unauthorized", http.StatusUnauthorized)
		return
	}
	if req.Capacity <= 0 {
		req.Capacity = 1
	}
	address := r.RemoteAddr
	if ip := peerIP(r); ip != nil {
		address = ip.String()
	}
	reg := &WorkerRegistration{
		Name:     req.Name,
		Address:  address,
		Capacity: req.Capacity,
		Version:  req.Version,
	}
	id := registry.Register(reg)
	log.Infof("Checker worker %v (%v) joined with %d slots", reg.Name, id, reg.Capacity)
	auditLog("cluster", "worker.join", reg.Name, "capacity="+strconv.Itoa(reg.Capacity))

	writeJSON(w, workerHelloResponse{WorkerID: id})
}

func handleWorkerClaim(w http.ResponseWriter, r *http.Request) {
	var req workerClaimRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil || !validClusterToken(req.Token) {
		http.Error(w, "Unauthorized", http.StatusUnauthorized)
		return
	}
	if !registry.Touch(req.WorkerID) {
		// The control node restarted: ask the worker to say hello again.
		http.Error(w, "Unknown worker", http.StatusGone)
		return
	}
	jobs := dispatcher.Claim(r.Context(), req.WorkerID, min(max(req.Max, 1), 64), 15*time.Second)
	writeJSON(w, jobs)
}

func handleWorkerResult(w http.ResponseWriter, r *http.Request) {
	var req workerResultRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil || !validClusterToken(req.Token) {
		http.Error(w, "Unauthorized", http.StatusUnauthorized)
		return
	}
	registry.Touch(req.WorkerID)
	registry.SetRunning(req.WorkerID, req.Running)
	// Jobs record the node name: the internal id means nothing to the
	// organizer reading the checker log.
	workerName := registry.NameOf(req.WorkerID)
	for _, res := range req.Results {
		res.Worker = workerName
		dispatcher.Complete(res)
		registry.Completed(req.WorkerID, res.Status)
	}
	w.WriteHeader(http.StatusOK)
}

func writeJSON(w http.ResponseWriter, payload interface{}) {
	w.Header().Set("Content-Type", "application/json")
	if err := json.NewEncoder(w).Encode(payload); err != nil {
		log.Errorf("Error encoding response: %v", err)
	}
}

func serveClusterAPI() {
	router := mux.NewRouter()

	router.HandleFunc("/worker/hello", handleWorkerHello).Methods("POST")
	router.HandleFunc("/worker/claim", handleWorkerClaim).Methods("POST")
	router.HandleFunc("/worker/result", handleWorkerResult).Methods("POST")
	router.HandleFunc("/node/traffic", handleTrafficIngest).Methods("POST")
	router.HandleFunc("/cluster/node-sync", handleNodeSync).Methods("POST")
	router.HandleFunc("/cluster/health", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, map[string]interface{}{
			"role":     processRole,
			"node":     processNode,
			"round":    db.GetExposedRound(),
			"workers":  len(registry.List()),
			"nodes":    len(nodeRegistry.Statuses()),
			"capacity": registry.Capacity(),
			"queue":    dispatcher.Stats(),
		})
	}).Methods("GET")

	log.Noticef("Starting cluster API on :8082")
	srv := &http.Server{
		Handler:      compressMiddleware(router),
		Addr:         "0.0.0.0:8082",
		WriteTimeout: 60 * time.Second,
		ReadTimeout:  60 * time.Second,
	}
	log.Fatal(srv.ListenAndServe())
}
