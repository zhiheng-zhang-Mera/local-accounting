package main

import (
	"sync"
	"time"
)

const (
	sessionHeartbeatSeconds = 3
	sessionTTLSeconds       = 12
	sessionGraceSeconds     = 5
)

type browserSessionManager struct {
	mu          sync.Mutex
	clients     map[string]time.Time
	firstSeen   bool
	emptySince  time.Time
	closing     bool
	shutdown    func()
	enabled     bool
	stopMonitor chan struct{}
}

func newBrowserSessionManager(enabled bool, shutdown func()) *browserSessionManager {
	m := &browserSessionManager{
		clients:     map[string]time.Time{},
		shutdown:    shutdown,
		enabled:     enabled,
		stopMonitor: make(chan struct{}),
	}
	go m.monitor()
	return m
}

func (m *browserSessionManager) hello(clientID string) {
	if clientID == "" {
		return
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.closing {
		return
	}
	m.clients[clientID] = time.Now()
	m.firstSeen = true
	m.emptySince = time.Time{}
}

func (m *browserSessionManager) heartbeat(clientID string) {
	if clientID == "" {
		return
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.closing {
		return
	}
	m.clients[clientID] = time.Now()
	if m.firstSeen && m.emptySince.IsZero() {
		m.emptySince = time.Time{}
	}
}

func (m *browserSessionManager) leave(clientID string) {
	m.mu.Lock()
	defer m.mu.Unlock()
	delete(m.clients, clientID)
}

func (m *browserSessionManager) activeCount() int {
	m.mu.Lock()
	defer m.mu.Unlock()
	return len(m.clients)
}

func (m *browserSessionManager) monitor() {
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()
	for {
		select {
		case <-m.stopMonitor:
			return
		case now := <-ticker.C:
			m.mu.Lock()
			for id, seen := range m.clients {
				if now.Sub(seen) > sessionTTLSeconds*time.Second {
					delete(m.clients, id)
				}
			}
			shouldShutdown := false
			if m.enabled && m.firstSeen && !m.closing {
				if len(m.clients) == 0 {
					if m.emptySince.IsZero() {
						m.emptySince = now
					} else if now.Sub(m.emptySince) >= sessionGraceSeconds*time.Second {
						m.closing = true
						shouldShutdown = true
					}
				} else {
					m.emptySince = time.Time{}
				}
			}
			m.mu.Unlock()
			if shouldShutdown {
				m.shutdown()
				return
			}
		}
	}
}

func (m *browserSessionManager) close() {
	m.mu.Lock()
	m.closing = true
	m.mu.Unlock()
}
