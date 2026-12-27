package sources

import (
	"net/http"
	"net/http/httptest"
	"net/url"
	"testing"
)

func TestHostedOpenSUSEJSONIndexDoesNotLeakQuery(t *testing.T) {
	const image = "opensuse-leap-image.x86_64-1.0.0-networkd-Build18.126.tar.xz"
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/mirror/" && r.Method == http.MethodGet && r.URL.Query().Has("jsontable") {
			w.Header().Set("Content-Type", "application/json")
			_, _ = w.Write([]byte(`{"data":[{"name":"opensuse-leap-image.x86_64-unavailable.tar.xz"},{"name":"opensuse-leap-image.aarch64-networkd.tar.xz"},{"name":"` + image + `"}]}`))
			return
		}
		if r.URL.Path == "/mirror/"+image && r.Method == http.MethodHead && r.URL.RawQuery == "" {
			w.WriteHeader(http.StatusOK)
			return
		}
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	defer server.Close()

	base, err := url.Parse(server.URL + "/mirror")
	if err != nil {
		t.Fatal(err)
	}
	source := &opensuse{common: common{client: server.Client()}}
	got, err := source.getTarballName(base, "leap", "x86_64")
	if err != nil {
		t.Fatal(err)
	}
	if got != image {
		t.Fatalf("selected %q, want %q", got, image)
	}
	if base.RawQuery != "" {
		t.Fatalf("index query leaked into base URL: %q", base.RawQuery)
	}
}
