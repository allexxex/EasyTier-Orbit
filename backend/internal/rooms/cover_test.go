package rooms

import "testing"

func TestRoomCover(t *testing.T) {
	f := setup(t)
	legacy := f.create(object{})
	if _, present := f.call(200, "GET", path(legacy), f.admin, nil)["cover"]; present {
		t.Fatal("old rooms must not require a cover")
	}
	f.call(400, "POST", "/api/admin/rooms", f.admin, object{"name": "test", "cover": "anything"})
	id := f.create(object{"cover": "forest"})
	if got := f.call(200, "PATCH", path(id), f.admin, object{"name": "renamed"})["cover"]; got != "forest" {
		t.Fatalf("rename lost the cover: %v", got)
	}
	for _, name := range []string{"city", "desert", "alpine"} {
		if got := f.call(200, "PATCH", path(id), f.admin, object{"cover": name})["cover"]; got != name {
			t.Fatalf("got %v, want %s", got, name)
		}
	}
	if got := f.call(400, "PATCH", path(id), f.admin, object{"cover": "../file.png"})["error"]; got != "invalid_cover" {
		t.Fatalf("unexpected error %v", got)
	}
	f.s.Close()
	f.open()
	if got := f.call(200, "GET", path(id), f.admin, nil)["cover"]; got != "alpine" {
		t.Fatalf("unexpected cover after restart: %v", got)
	}
	if _, present := f.call(200, "PATCH", path(id), f.admin, object{"cover": ""})["cover"]; present {
		t.Fatal("empty cover should revert to the default")
	}
}
