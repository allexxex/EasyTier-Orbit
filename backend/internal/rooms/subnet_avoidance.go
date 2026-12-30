package rooms

import (
	"bytes"
	"encoding/json"
)

// Hints apply to one creation request only. The client never sends interface
// names, host addresses or routes, just inclusive /24 offsets inside our pool.
type subnetAvoidance struct {
	pool    string
	blocked []bool
}

func parseSubnetAvoidance(raw json.RawMessage) (*subnetAvoidance, error) {
	var in struct {
		Pool   string      `json:"pool"`
		Ranges [][]*uint16 `json:"ranges"` // pointers distinguish null from offset zero
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.DisallowUnknownFields()
	if decoder.Decode(&in) != nil || in.Ranges == nil || len(in.Ranges) > 512 {
		return nil, bad("invalid_subnet_avoidance")
	}
	p, err := parsePool(in.Pool)
	if err != nil {
		return nil, bad("invalid_subnet_avoidance")
	}
	// RFC1918 pools have at most 65,536 /24s. Ordered, disjoint ranges
	// also bound validation work regardless of how broad the hints are.
	avoid := &subnetAvoidance{pool: in.Pool, blocked: make([]bool, 1<<(24-p.Bits()))}
	prev := -1
	for _, pair := range in.Ranges {
		if len(pair) != 2 || pair[0] == nil || pair[1] == nil {
			return nil, bad("invalid_subnet_avoidance")
		}
		start, end := int(*pair[0]), int(*pair[1])
		if start <= prev || end < start || end >= len(avoid.blocked) {
			return nil, bad("invalid_subnet_avoidance")
		}
		for i := start; i <= end; i++ {
			avoid.blocked[i] = true
		}
		prev = end
	}
	return avoid, nil
}
