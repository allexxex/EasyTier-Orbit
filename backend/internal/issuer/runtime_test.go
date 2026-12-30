package issuer

import "testing"

func TestRuntimeVersion(t *testing.T) {
	for _, version := range []string{"2.6.4", "2.6.4-dev", "2.7.2", "2.7.10", "2.7.2-a9cb72d3-20261215", "2.7.2-v2.7.2-20261215"} {
		if actual, err := runtimeVersion("easytier-core "+version+"\n", "easytier-core"); err != nil || actual != version {
			t.Fatal(version, actual, err)
		}
	}
	for _, value := range []string{"easytier-cli 2.7.2", "easytier-core 2.7.1", "easytier-core 2.7.02",
		"easytier-core 2.7.3-dev", "easytier-core 2.8.0", "easytier-core 2.7.2\nextra"} {
		if _, err := runtimeVersion(value, "easytier-core"); err == nil {
			t.Fatal("accepted", value)
		}
	}
}
