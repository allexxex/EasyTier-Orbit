package rooms

import (
	"context"
	"fmt"
	"log"
	"slices"
	"sync"
	"time"

	"etrooms/internal/policy"
	"github.com/google/uuid"
)

// Keep RPC outside the store lock. A slow or unavailable relay cannot block a
// heartbeat, offline removal, or issuance in another room.
func (s *Service) Run(ctx context.Context) {
	var tasks sync.WaitGroup
	defer tasks.Wait()
	tasks.Go(func() {
		t := time.NewTicker(1200 * time.Millisecond)
		defer t.Stop()
		for {
			s.observe(ctx)
			select {
			case <-ctx.Done():
				return
			case <-t.C:
			}
		}
	})
	tick := time.NewTicker(2 * time.Second)
	defer tick.Stop()
	last := map[string]time.Time{}
	for {
		if ctx.Err() != nil {
			return
		}
		if err := s.expire(time.Now().UTC()); err != nil {
			log.Print("room maintenance could not be persisted")
		}
		st := s.snapshot()
		for id, r := range st.Rooms {
			dirty := r.Deleting || st.pending(id) > 0 || (!r.Enabled && !r.DrainUntil.IsZero())
			for _, m := range st.Members {
				if m.RoomID == id && m.PrivateKey == "" && st.eligible(m, time.Now()) && !m.Stopping {
					dirty = true
				}
			}
			if !dirty && time.Since(last[id]) < 10*time.Second {
				continue
			}
			s.mu.Lock()
			if s.active[id] || len(s.active) >= 8 {
				s.mu.Unlock()
				continue
			}
			s.active[id] = true
			s.mu.Unlock()
			last[id] = time.Now()
			tasks.Go(func() {
				err := s.reconcile(ctx, id)
				s.mu.Lock()
				if err != nil {
					s.status[id] = "retrying"
				}
				delete(s.active, id)
				s.mu.Unlock()
			})
		}
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
		case <-s.wake:
		}
	}
}
func (s *Service) expire(now time.Time) error {
	return s.update(func(st state) ([]event, error) {
		var events []event
		for id, r := range st.Rooms {
			if !r.Deleting && r.expired(now) {
				st.removeRoom(id)
				events = append(events, event{"system", "room.expired", id})
			}
		}
		for k, m := range st.Members {
			if m.CredentialID != "" && m.Deadline.Sub(now) < min(s.opt.TTL/10, 10*time.Minute) {
				r := st.Rooms[m.RoomID]
				if r.Expires != nil && !r.Expires.After(m.Deadline.Add(2*time.Second)) && now.Before(m.Deadline) {
					continue
				}
				m.CredentialID = ""
				st.Members[k] = m
			}
		}
		return events, nil
	})
}
func (s *Service) setStatus(id, status string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.status[id] = status
}
func (s *Service) reconcile(ctx context.Context, id string) error {
	st := s.snapshot()
	r, exists := st.Rooms[id]
	if !exists {
		return nil
	}
	net := r.network()
	for cid, job := range st.Revokes {
		if job.RoomID != id {
			continue
		}
		if err := s.signer.Revoke(ctx, net, cid); err != nil {
			return err
		}
		if err := s.update(func(next state) ([]event, error) {
			delete(next.Revokes, cid)
			// Leave the issuer connected briefly for credential invalidations
			// to propagate, including when the last member is removed.
			current := next.Rooms[id]
			current.DrainUntil = time.Now().UTC().Add(12 * time.Second)
			next.Rooms[id] = current
			return []event{{"system", "credential.revoked", key(id, job.DeviceID)}}, nil
		}); err != nil {
			return err
		}
	}
	st = s.snapshot()
	r = st.Rooms[id]
	if st.pending(id) > 0 {
		return nil
	}
	if !r.active(time.Now()) {
		if time.Now().Before(r.DrainUntil) {
			s.setStatus(id, "draining")
			return nil
		}
		s.signer.Stop(id)
		s.setStatus(id, "disabled")
		if r.Deleting || !r.DrainUntil.IsZero() {
			return s.update(func(next state) ([]event, error) {
				current := next.Rooms[id]
				if current.Deleting && next.pending(id) == 0 {
					next.Retired[current.NetworkName] = true
					delete(next.Rooms, id)
				} else if !current.Enabled {
					current.DrainUntil = time.Time{}
					next.Rooms[id] = current
				}
				return nil, nil
			})
		}
		return nil
	}
	if err := s.signer.Ensure(ctx, net); err != nil {
		return err
	}
	s.setStatus(id, "ready")
	for _, row := range st.roomMembers(id) {
		if row.PrivateKey != "" || row.Stopping || !st.eligible(row, time.Now()) {
			continue
		}
		if err := s.issue(ctx, key(id, row.DeviceID)); err != nil {
			return err
		}
	}
	return nil
}
func (s *Service) issue(ctx context.Context, k string) error {
	// Persist the ID before the external side effect. If the process crashes the
	// next pass retries the same ID. Concurrent kicks retain it for revocation.
	var ticket member
	var groups []string
	var rid string
	var r room
	err := s.update(func(st state) ([]event, error) {
		now := time.Now().UTC()
		m, ok := st.Members[k]
		if !ok || !st.eligible(m, now) || m.Stopping || m.PrivateKey != "" || st.pending(m.RoomID) > 0 {
			return nil, nil
		}
		rid = m.RoomID
		r = st.Rooms[rid]
		if m.CredentialID == "" {
			m.CredentialID = uuid.NewString()
			m.Deadline = now.Add(s.opt.TTL)
			if r.Expires != nil && r.Expires.Before(m.Deadline) {
				m.Deadline = *r.Expires
			}
			st.Members[k] = m
		}
		ticket = m
		groups = policy.Groups(st.identity(m))
		return nil, nil
	})
	if err != nil || rid == "" {
		return err
	}
	ttl := time.Until(ticket.Deadline)
	if ttl < time.Second {
		return nil
	}
	if len(groups) == 0 {
		return fmt.Errorf("invalid credential groups")
	}
	value, err := s.signer.Issue(ctx, r.network(), ticket.CredentialID, groups, ttl)
	if err != nil {
		return err
	}
	if value == "" {
		return fmt.Errorf("empty credential")
	}
	return s.update(func(st state) ([]event, error) {
		m, ok := st.Members[k]
		if !ok || m.CredentialID != ticket.CredentialID || !st.eligible(m, time.Now()) || !slices.Equal(groups, policy.Groups(st.identity(m))) {
			st.revoke(ticket)
			return nil, nil
		}
		m.PrivateKey = value
		st.Members[k] = m
		return []event{{"system", "credential.issued", k}}, nil
	})
}

func (s *Service) observe(ctx context.Context) {
	// Take the list of pending stops BEFORE the poll; an older empty sample
	// must not acknowledge a newly requested stop.
	before := s.snapshot()
	sample, err := s.web.Snapshot(ctx)
	s.mu.Lock()
	if err != nil {
		s.lastPoll = time.Time{}
		s.mu.Unlock()
		return
	}
	s.live = sample
	s.lastPoll = time.Now()
	s.mu.Unlock()
	// Absence from a missing/failed device snapshot is not confirmation.
	// Compare with the pre-poll tombstones to prevent races with fresh deletions.
	for id, retired := range before.RetiredInstances {
		instances := sample[retired.DeviceID]
		if instances == nil {
			continue
		}
		if _, found := instances[id]; found {
			continue
		}
		if err := s.update(func(st state) ([]event, error) {
			if current, ok := st.RetiredInstances[id]; ok && current == retired {
				delete(st.RetiredInstances, id)
			}
			return nil, nil
		}); err != nil {
			log.Print("could not confirm retired instance stop")
		}
	}
	for k, m := range before.Members {
		if !m.Stopping || sample[m.DeviceID] == nil {
			continue
		}
		if _, found := sample[m.DeviceID][m.InstanceID]; found {
			continue
		}
		err = s.update(func(st state) ([]event, error) {
			current, ok := st.Members[k]
			if !ok || current.InstanceID != m.InstanceID || !current.Stopping {
				return nil, nil
			}
			current.Stopping = false
			st.Members[k] = current
			return []event{{"system", "instance.stopped", k}}, nil
		})
		if err != nil {
			log.Print("could not confirm instance stop")
		}
	}
}
