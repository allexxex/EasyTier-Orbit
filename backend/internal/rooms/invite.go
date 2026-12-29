package rooms

import (
	"crypto/sha256"
	"encoding/base64"
	"io"
	"net/http"
	"strconv"
)

// The device API serves the same public document for every invitation. Only
// the browser sees the fragment. No request to look up a room is needed.
const inviteStyle = `
:root{font-family:Inter,"Segoe UI","Microsoft YaHei UI",system-ui,sans-serif;color:#172135;background:#f5f7fb;line-height:1.6}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;min-height:100vh;min-height:100dvh;display:grid;place-items:center;padding:22px}
main{border:1px solid #e4e9f2;background:white;width:min(100%,442px);min-width:0;border-radius:22px;padding:clamp(22px,6vw,36px);box-shadow:0 12px 45px #2134570a}
header{display:flex;align-items:center;gap:9px;font:600 16px/1.5 "Segoe UI",system-ui,sans-serif}
svg{width:32px;height:32px}
h1{font-weight:650;font-size:24px;margin:26px 0 5px;letter-spacing:-.4px}
p{margin:0;font-size:14px;color:#55647a}
dl{margin:20px 0 18px;padding:15px 17px;background:#f5f7fb;border-radius:14px}
dt,label{font-size:13px;color:#54647d}
dd{margin:2px 0 0;overflow-wrap:anywhere;font-size:15px;font-weight:550}
dd+dt{margin-top:13px}
#code{font:600 25px/1.42 ui-monospace,Consolas,monospace;letter-spacing:.14em}
textarea,button{font:inherit;display:block;width:100%;border-radius:10px}
textarea{resize:none;overflow-wrap:anywhere;padding:10px 12px;border:1px solid #dce2ed;background:white;color:#283447;font-size:14px;margin:6px 0 12px}
button{font-weight:550;border:0;cursor:pointer;min-height:46px;background:#425cef;color:white;font-size:15px}
button:hover{background:#3048d2}
:focus-visible{outline:3px solid #a3b1ff;outline-offset:3px}
#message{font-size:13px;margin-top:10px;color:#405778}
#message:empty{display:none}
small{display:block;margin-top:16px;color:#64748b;font-size:13px}
`

const inviteScript = `
"use strict";
const byId = id => document.getElementById(id);
const link = byId("link");
const hint = byId("message");
function render() {
  const loc = window.location;
  const hash = loc.hash;
  const ok = loc.protocol === "https:" && loc.port !== "0" && loc.origin.length <= 1024 && !loc.hostname.endsWith(".") &&
    loc.href.length <= 1050 && !loc.username && !loc.password &&
    !loc.search && loc.pathname === "/invite" && /^#[a-zA-Z0-9]{6}$/.test(hash);
  const code = ok ? hash.slice(1).toUpperCase() : "";
  byId("details").hidden = !ok;
  byId("invalid").hidden = ok;
  byId("address").textContent = ok ? loc.origin : "";
  byId("code").textContent = code;
  link.value = ok ? loc.origin + "/invite#" + code : "";
  hint.textContent = "";
}
window.addEventListener("hashchange", render);
render();
link.addEventListener("click", () => link.select());
byId("copy").addEventListener("click", async () => {
  const value = link.value;
  if (!value) return;
  try {
    await navigator.clipboard.writeText(value);
    if (link.value === value) hint.textContent = "邀请链接已复制，请粘贴到 Orbit 客户端。";
  } catch {
    if (link.value !== value) return;
    link.focus();
    link.select();
    hint.textContent = "请按 Ctrl+C 或长按链接，手动复制。";
  }
});
`

const inviteDocument = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer">
<link rel="icon" href="data:,">
<title>房间邀请 · EasyTier Orbit</title>
<style>` + inviteStyle + `</style>
</head>
<body>
<main>
<header>
<svg viewBox="0 0 32 32" aria-hidden="true">
<rect width="32" height="32" rx="9" fill="#425cef"/>
<circle cx="16" cy="16" r="6.7" fill="#fff"/>
<ellipse cx="16" cy="16" rx="12.4" ry="5.5" fill="none" stroke="#fff" stroke-width="1.3" transform="rotate(-34 16 16)"/>
</svg>
EasyTier Orbit
</header>
<section id="details" hidden>
<h1>房间邀请</h1>
<p>请先与邀请人核对设备接入地址，再将邀请链接粘贴到 Orbit 客户端。</p>
<dl>
<dt>设备接入地址</dt><dd id="address"></dd>
<dt>房间号</dt><dd id="code"></dd>
</dl>
<label for="link">邀请链接</label>
<textarea id="link" rows="2" readonly spellcheck="false" autocomplete="off"></textarea>
<button id="copy" type="button">复制邀请链接</button>
<p id="message" role="status"></p>
<small>首次连接需要先在客户端报到。服务器或房间可能需要密码，请向邀请人单独获取。此页面无需输入密码。</small>
</section>
<section id="invalid">
<h1>邀请链接无效</h1>
<p>请让邀请人重新发送完整的 HTTPS 链接，包含末尾的 # 和六位房间号。</p>
<noscript><p>请启用 JavaScript，或将完整链接直接粘贴到 Orbit 客户端。</p></noscript>
</section>
</main>
<script>` + inviteScript + `</script>
</body>
</html>`

func inviteHash(s string) string {
	sum := sha256.Sum256([]byte(s))
	return "'sha256-" + base64.StdEncoding.EncodeToString(sum[:]) + "'"
}

var invitePolicy = "default-src 'none'; script-src " + inviteHash(inviteScript) +
	"; style-src " + inviteHash(inviteStyle) +
	"; img-src data:; connect-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"

func invite(w http.ResponseWriter, r *http.Request) error {
	if r.URL.EscapedPath() != "/invite" || r.URL.RawQuery != "" || r.URL.ForceQuery {
		http.NotFound(w, r)
		return nil
	}
	h := w.Header()
	h.Set("Content-Type", "text/html; charset=utf-8")
	h.Set("Content-Length", strconv.Itoa(len(inviteDocument)))
	h.Set("Content-Security-Policy", invitePolicy)
	h.Set("Referrer-Policy", "no-referrer")
	h.Set("X-Frame-Options", "DENY")
	w.WriteHeader(http.StatusOK)
	if r.Method != http.MethodHead {
		_, _ = io.WriteString(w, inviteDocument)
	}
	return nil
}
