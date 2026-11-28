// Native notifications for the desktop shell, with a Web Notifications fallback in a browser.
// Only short, fixed strings are shown: never task contents, arguments or tokens.
(function () {
  const tauri = window.__TAURI__ && window.__TAURI__.notification;
  async function allowed() {
    if (tauri) {
      if (await tauri.isPermissionGranted()) return true;
      return (await tauri.requestPermission()) === "granted";
    }
    return "Notification" in window && Notification.permission === "granted";
  }
  window.jarvisNotify = async function (title, body) {
    try {
      if (!(await allowed())) return false;
      if (tauri) tauri.sendNotification({ title, body });
      else new Notification(title, { body, tag: title });
      return true;
    } catch (_) { return false; }
  };
  // Mirrors "desktop control is live" onto the tray (the shell hides to the tray on close).
  let lastIndicator = null;
  window.jarvisIndicator = function (active) {
    if (active === lastIndicator) return;
    lastIndicator = active;
    const core = window.__TAURI__ && window.__TAURI__.core;
    if (core) core.invoke("set_desktop_indicator", { active }).catch(() => {});
    if (active) window.jarvisNotify("JARVIS desktop control", "Screen or input control was granted.");
  };
  window.jarvisEnableNotifications = async function () {
    if (tauri) return allowed();
    if (!("Notification" in window)) return false;
    return (await Notification.requestPermission()) === "granted";
  };
})();
