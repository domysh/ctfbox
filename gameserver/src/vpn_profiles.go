package main

import (
	"encoding/json"
	"net"
	"net/http"
	"strconv"
	"strings"

	"game/log"

	"github.com/gorilla/mux"
)

/*
	A VPN profile is one WireGuard peer, and one peer is one laptop. Suspending
	it cuts that laptop off the game network and leaves the rest of its team
	playing, which is what a network ban cannot do: that one takes the whole
	team out.

	The desired set is stored on the control node and every router converges to
	it on its reconcile tick, the same way it converges to the network state and
	the team bans. A router that restarts comes back with every peer its
	wg0.conf declares and drops the suspended ones again on its own.
*/

// profileAddress normalises the address of a profile and refuses what cannot be
// one: player profiles live at 10.80.<team>.<n>, the organizers' at
// 10.80.253.<n>.
func profileAddress(raw string) (string, bool) {
	address := strings.TrimSpace(raw)
	parsed := net.ParseIP(address)
	if parsed == nil || parsed.To4() == nil {
		return "", false
	}
	octets := parsed.To4()
	if octets[0] != 10 || octets[1] != 80 {
		return "", false
	}
	return parsed.To4().String(), true
}

// adminProfileSubnet is the third octet of the organizers' own profiles.
const adminProfileSubnet = 253

type vpnProfileView struct {
	Address   string `json:"address"`
	TeamID    int    `json:"team_id"` // -1 for the organizers
	Profile   int    `json:"profile"`
	Suspended bool   `json:"suspended"`
	Admin     bool   `json:"admin"`
}

// describeProfile reads the owner of a profile out of its address, which must be
// one profileAddress accepted.
func describeProfile(address string, suspended bool) vpnProfileView {
	octets := net.ParseIP(address).To4()
	view := vpnProfileView{
		Address:   address,
		TeamID:    int(octets[2]),
		Profile:   int(octets[3]),
		Suspended: suspended,
	}
	if view.TeamID == adminProfileSubnet {
		view.TeamID = -1
		view.Admin = true
	}
	return view
}

// handleAdminVPNProfiles lists what is currently suspended. The profiles
// themselves are enumerated by the monitoring endpoint, which knows their
// traffic; this one is the authority on what is cut off.
func handleAdminVPNProfiles(w http.ResponseWriter, r *http.Request) {
	suspended := gs.SuspendedProfiles()
	out := make([]vpnProfileView, 0, len(suspended))
	for _, address := range suspended {
		out = append(out, describeProfile(address, true))
	}
	writeJSON(w, map[string]interface{}{"suspended": out})
}

func handleAdminSuspendProfile(w http.ResponseWriter, r *http.Request) {
	address, ok := profileAddress(mux.Vars(r)["address"])
	if !ok {
		http.Error(w, "Not a VPN profile address", http.StatusBadRequest)
		return
	}

	var body struct {
		Suspended bool `json:"suspended"`
	}
	if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
		http.Error(w, "Invalid body", http.StatusBadRequest)
		return
	}

	// Cutting off the profile you are connected through would lock you out of
	// the control room with no way back in but a terminal on the server.
	if body.Suspended && peerIP(r) != nil && address == peerIP(r).String() {
		http.Error(w,
			"That is the profile you are connected through: suspending it would lock you out",
			http.StatusConflict)
		return
	}

	// The routers pick this up on their next reconcile tick.
	gs.SetProfileSuspended(address, body.Suspended)

	profile := describeProfile(address, body.Suspended)
	action, state := "vpn.resume", "active"
	if body.Suspended {
		action, state = "vpn.suspend", "suspended"
	}
	detail := "team=" + strconv.Itoa(profile.TeamID)
	if profile.Admin {
		detail = "admin profile"
	}
	auditLog(adminActor(r), action, address, detail)
	log.Noticef("VPN profile %v is now %v", address, state)
	writeJSON(w, profile)
}
