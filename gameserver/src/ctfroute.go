package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/http"
	"strings"
	"sync"
	"time"

	"game/log"
)

// ctfRouteCommand talks to the router container sitting next to us through the
// shared unix socket. It has a deadline because the game loop waits for it.
func ctfRouteCommand(cmd string) error {
	conn, err := net.Dial("unix", "/unixsk/ctfroute.sock")
	if err != nil {
		return err
	}
	defer conn.Close()
	if err := conn.SetDeadline(time.Now().Add(15 * time.Second)); err != nil {
		return err
	}

	reader := bufio.NewReader(conn)
	expect := func(want string) error {
		line, err := reader.ReadString('\n')
		if err != nil {
			return err
		}
		if line = strings.TrimSpace(line); line != want {
			return fmt.Errorf("unexpected response from the router to %s: %q", cmd, line)
		}
		return nil
	}
	if err := expect("HELO"); err != nil {
		return err
	}
	if _, err := fmt.Fprintln(conn, cmd); err != nil {
		return err
	}
	return expect("OK")
}

var routerAgentClient = &http.Client{Timeout: 10 * time.Second}

// remoteRouterNodes are the vpn nodes of a distributed deployment that are not
// reachable through the local unix socket.
func remoteRouterNodes() []NodeInfo {
	nodes := make([]NodeInfo, 0)
	for _, node := range conf.Nodes {
		if node.Name != processNode && node.RunsRouter() {
			nodes = append(nodes, node)
		}
	}
	return nodes
}

// errNodeNotJoined means a router has not checked in yet, so there is no
// address to reach its agent at. It is not a failure: the router converges to
// the stored state on its first reconcile tick, which is what the check in is.
var errNodeNotJoined = errors.New("node has not joined the cluster yet")

func sendRouterAgentCommand(node NodeInfo, cmd string) error {
	payload, err := json.Marshal(map[string]string{"token": conf.Token, "cmd": cmd})
	if err != nil {
		return err
	}
	// The agent listens inside the game network only: its port is deliberately
	// not published, so the address a node checked in from is the only one that
	// can reach it. There is no fallback to the configured address — that one
	// is where the node lives on its own network, where nothing is listening.
	address := nodeRegistry.Address(node.Name)
	if address == "" {
		return fmt.Errorf("%s: %w", node.Name, errNodeNotJoined)
	}
	url := fmt.Sprintf("http://%s:8090/ctfroute", address)
	resp, err := routerAgentClient.Post(url, "application/json", bytes.NewReader(payload))
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("router node %s returned %d", node.Name, resp.StatusCode)
	}
	return nil
}

// ctfRouteBroadcast applies a network command on every router of the cluster.
func ctfRouteBroadcast(cmd string) error {
	localErr := ctfRouteCommand(strings.ToUpper(cmd))

	var wg sync.WaitGroup
	var mu sync.Mutex
	var failures []string
	var waiting []string
	for _, node := range remoteRouterNodes() {
		wg.Add(1)
		go func(node NodeInfo) {
			defer wg.Done()
			err := sendRouterAgentCommand(node, strings.ToLower(cmd))
			if err == nil {
				return
			}
			mu.Lock()
			defer mu.Unlock()
			if errors.Is(err, errNodeNotJoined) {
				waiting = append(waiting, node.Name)
				return
			}
			failures = append(failures, node.Name+": "+err.Error())
		}(node)
	}
	wg.Wait()

	// A node that has not joined yet is the normal state of a cluster coming
	// up, not something to shout about: it gets the state on its first check
	// in, which is exactly what the reconcile loop is for.
	if len(waiting) > 0 {
		log.Infof("%v not applied on %v yet: still waiting for them to join",
			cmd, strings.Join(waiting, ", "))
	}
	if len(failures) > 0 {
		log.Errorf("Network command %v failed on: %v", cmd, strings.Join(failures, ", "))
		return errors.New("network command failed on " + strings.Join(failures, ", "))
	}
	return localErr
}

// setNetworkTo records what the network is supposed to look like and then tries
// to make it so.
//
// The order matters: the desired state is stored even when the broadcast fails,
// because that state is what the routers converge to on their next check in. A
// node that was down, or that had not joined yet, would otherwise never learn
// the game had started.
func setNetworkTo(state string, command string) error {
	gs.setNetworkState(state)
	if err := ctfRouteBroadcast(command); err != nil {
		log.Warningf("Network is %v but some routers did not get it yet (%v), they will catch up", state, err)
		return err
	}
	log.Infof("Network %v", state)
	return nil
}

func CtfRouteUnlock() error { return setNetworkTo("unlocked", "UNLOCK") }

func CtfRouteLock() error { return setNetworkTo("locked", "LOCK") }

func CtfRouteFreeze() error { return setNetworkTo("frozen", "FREEZE") }

// CtfRouteBanTeam cuts a team off the game network on every router node.
func CtfRouteBanTeam(teamID int) error {
	return ctfRouteBroadcast(fmt.Sprintf("BAN %d", teamID))
}

func CtfRouteUnbanTeam(teamID int) error {
	return ctfRouteBroadcast(fmt.Sprintf("UNBAN %d", teamID))
}
