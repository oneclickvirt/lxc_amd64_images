#!/usr/bin/env python3
"""Teach the pinned distrobuilder release to read the current openSUSE index."""

from pathlib import Path
import sys


MARKER = "hosted-json-mirror-index"
HTML_QUERY_IMPORT = '"github.com/antchfx/htmlquery"'


def patch_opensuse(path: Path) -> None:
    source = path.read_text()
    if MARKER in source:
        return
    if source.count("func (s *opensuse) getTarballName(") != 1:
        raise ValueError("unexpected distrobuilder OpenSUSE parser")
    if source.count(HTML_QUERY_IMPORT) != 1 or '"encoding/json"' in source:
        raise ValueError("unexpected distrobuilder OpenSUSE imports")

    source = source.replace('"errors"', '"encoding/json"\n\t"errors"', 1)
    source = source.replace("\n\t" + HTML_QUERY_IMPORT, "", 1)
    start = source.index("func (s *opensuse) getTarballName(")
    end = source.index("\nfunc (s *opensuse) validateURL(", start)
    replacement = r'''// hosted-json-mirror-index
func (s *opensuse) getTarballName(u *url.URL, release, arch string) (string, error) {
	indexURL := *u
	indexURL.Path = strings.TrimSuffix(indexURL.Path, "/") + "/"
	query := indexURL.Query()
	query.Set("jsontable", "")
	indexURL.RawQuery = query.Encode()
	resp, err := s.client.Get(indexURL.String())
	if err != nil {
		return "", fmt.Errorf("Failed to fetch URL %q: %w", indexURL.String(), err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return "", fmt.Errorf("Unexpected status code %d from %q", resp.StatusCode, indexURL.String())
	}
	var result struct {
		Data []struct {
			Name string `json:"name"`
		} `json:"data"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&result); err != nil {
		return "", fmt.Errorf("Failed to parse JSON response: %w", err)
	}
	if strings.HasSuffix(arch, "86") {
		arch = "ix86"
	}
	re := regexp.MustCompile(fmt.Sprintf("^opensuse-%s-image\\.%s[A-Za-z0-9._-]*\\.tar\\.xz$", regexp.QuoteMeta(release), regexp.QuoteMeta(arch)))
	var builds []string
	for _, item := range result.Data {
		name := strings.TrimPrefix(item.Name, "./")
		if !re.MatchString(name) {
			continue
		}
		if strings.Contains(name, "Build") {
			builds = append(builds, name)
			continue
		}
		if s.validateURL(*u, name) {
			return name, nil
		}
	}
	if len(builds) > 0 {
		sort.Strings(builds)
		for i := len(builds) - 1; i >= 0; i-- {
			if s.validateURL(*u, builds[i]) {
				return builds[i], nil
			}
		}
	}
	return "", errors.New("Failed to find tarball name")
}
'''
    suffix = source[end:]
    if "resp.StatusCode == http.StatusNotFound" in suffix:
        suffix = suffix.replace("if resp.StatusCode == http.StatusNotFound {",
                                "defer resp.Body.Close()\n\tif resp.StatusCode < 200 || resp.StatusCode >= 300 {")
    # The first HEAD follows redirects to the serving mirror.
    prefix = source[:start].replace("baseURL, fname = path.Split(resp.Request.URL.String())",
                                    "resp.Body.Close()\n\tbaseURL, fname = path.Split(resp.Request.URL.String())")
    path.write_text(prefix + replacement + suffix)


if __name__ == "__main__":
    patch_opensuse(Path(sys.argv[1]))
