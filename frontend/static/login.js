/* login.js · 登录页交互（原生 JS，不依赖 Bootstrap） */
(function () {
  "use strict";

  var form = document.getElementById("login-form");
  var errBox = document.getElementById("login-error");
  var btn = document.getElementById("btn-login");
  var spinner = document.getElementById("login-spinner");
  var icon = document.getElementById("login-icon");
  var userInput = document.getElementById("username");
  var pwdInput = document.getElementById("password");

  function showError(msg) {
    errBox.textContent = msg;
    errBox.classList.remove("d-none");
  }

  function clearError() {
    errBox.classList.add("d-none");
    errBox.textContent = "";
  }

  function setBusy(busy) {
    btn.disabled = busy;
    spinner.classList.toggle("d-none", !busy);
    icon.classList.toggle("d-none", busy);
    userInput.readOnly = busy;
    pwdInput.readOnly = busy;
  }

  // 密码可见性切换
  var eye = document.querySelector(".wl-eye");
  if (eye) {
    eye.addEventListener("click", function () {
      var show = pwdInput.type === "password";
      pwdInput.type = show ? "text" : "password";
      eye.innerHTML = '<i class="bi ' + (show ? "bi-eye-slash" : "bi-eye") + '"></i>';
      pwdInput.focus();
    });
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    clearError();

    var username = userInput.value.trim();
    var password = pwdInput.value;
    if (!username || !password) {
      showError("请输入用户名和密码");
      (username ? pwdInput : userInput).focus();
      return;
    }

    setBusy(true);
    fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: username, password: password })
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) {
          var msg = (data && data.detail) || "登录失败，请检查用户名与密码";
          throw new Error(msg);
        }
        return data;
      });
    }).then(function () {
      location.href = "/";
    }).catch(function (ex) {
      showError(ex.message || "网络错误，请稍后重试");
      setBusy(false);
      pwdInput.select();
    });
  });

  // 图标字体不可用时隐藏字形，避免豆腐块
  if (document.fonts && document.fonts.check) {
    document.fonts.ready.then(function () {
      try {
        if (!document.fonts.check('16px "bootstrap-icons"')) {
          document.documentElement.classList.add("wl-no-icons");
        }
      } catch (e) { /* 忽略 */ }
    });
  }

  // 首次进入：显示局域网访问地址（保持原有行为）
  fetch("/api/me").then(function (r) { return r.json(); }).then(function (d) {
    var info = document.getElementById("access-info");
    if (d && d.lan_ips && d.lan_ips.length) {
      info.textContent = "局域网访问地址：http://" + d.lan_ips[0] + ":" + d.port;
    }
  }).catch(function () { /* 忽略 */ });

  userInput.focus();
})();
