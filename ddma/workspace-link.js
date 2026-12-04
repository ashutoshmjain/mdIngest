// Shared Workspace home-link definition (ONE definition — do not hardcode the
// workspace URL in app files). The workspace landing page lives on port 8088
// of the SAME host that serves the app, so the URL is derived at runtime from
// window.location.hostname with loopback normalization (127.0.0.1 / ::1 ->
// localhost, Issue 180 — WSL2 port forwarding refuses 127.0.0.1:8088 while
// localhost:8088 works; non-loopback LAN/Docker/cloud hosts stay unchanged).
// Mirrored copies (ingest/ and ddma/) are byte-identical; to change the port
// or path, edit here and mirror.
// Usage in app HTML:
//   <a data-workspace-home ...>... label ...</a>
//   <a data-workspace-home data-workspace-page="cockpit.html" ...>cockpit</a>
// plus one include per page: <script src="workspace-link.js"></script>
(function () {
  function normalizeLoopbackHost(host) {
    var raw = (host == null ? '' : String(host)).trim();
    var h = raw.toLowerCase();
    if (!h || h === '127.0.0.1' || h === '::1' || h === '[::1]' || h === 'localhost') {
      return 'localhost';
    }
    return raw;
  }
  function effectiveHost(hostOverride) {
    var src = (hostOverride !== undefined)
      ? hostOverride
      : (typeof window !== 'undefined' && window.location ? window.location.hostname : '');
    return normalizeLoopbackHost(src);
  }
  function workspaceBaseUrl(hostOverride) {
    return 'http://' + effectiveHost(hostOverride) + ':8088/';
  }
  function cutroomBaseUrl(hostOverride) {
    return 'http://' + effectiveHost(hostOverride) + ':8000/';
  }
  function beatsBaseUrl(hostOverride) {
    return 'http://' + effectiveHost(hostOverride) + ':8001/';
  }
  function applyWorkspaceLinks() {
    if (typeof document === 'undefined') return;
    document.querySelectorAll('a[data-workspace-home]').forEach(function (a) {
      a.href = workspaceBaseUrl() + (a.getAttribute('data-workspace-page') || '');
    });
    document.querySelectorAll('a[data-cutroom-home]').forEach(function (a) {
      a.href = cutroomBaseUrl() + (a.getAttribute('data-cutroom-page') || 'curator.html');
    });
    document.querySelectorAll('a[data-beats-home]').forEach(function (a) {
      a.href = beatsBaseUrl() + (a.getAttribute('data-beats-page') || 'beats.html');
    });
  }
  // Shared helpers for app code (e.g. the Curator Workspace button handler) and tests.
  if (typeof window !== 'undefined') {
    window.deepdiveNormalizeHost = normalizeLoopbackHost;
    window.deepdiveWorkspaceUrl = workspaceBaseUrl;
    window.deepdiveCutroomUrl = cutroomBaseUrl;
    window.deepdiveBeatsUrl = beatsBaseUrl;
  }
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
      normalizeLoopbackHost: normalizeLoopbackHost,
      workspaceBaseUrl: workspaceBaseUrl,
      cutroomBaseUrl: cutroomBaseUrl,
      beatsBaseUrl: beatsBaseUrl,
    };
  }
  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', applyWorkspaceLinks);
    } else {
      applyWorkspaceLinks();
    }
  }
})();
