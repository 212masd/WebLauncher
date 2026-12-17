document.getElementById("login-form").addEventListener("submit", async e => {
  e.preventDefault();
  const err = document.getElementById("login-error");
  err.classList.add("hidden");
  try {
    const res = await fetch("/api/login", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: document.getElementById("username").value,
        password: document.getElementById("password").value,
      }),
    });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      err.textContent = d.detail || "登录失败"; err.classList.remove("hidden");
      return;
    }
    location.href = "/";
  } catch (ex) {
    err.textContent = "网络错误：" + ex.message; err.classList.remove("hidden");
  }
});
fetch("/api/me").then(r => r.json()).then(d => {
  if (d.lan_ips && d.lan_ips.length)
    document.getElementById("access-info").textContent =
      "局域网访问地址：http://" + d.lan_ips[0] + ":" + d.port;
});
