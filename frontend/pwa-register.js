// Registrazione SW + prompt installazione (mai forzato, mai a ogni visita).
(function () {
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () =>
      navigator.serviceWorker.register("/service-worker.js").catch(() => {}));
  }
  let deferred = null;
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferred = e;
    if (!localStorage.getItem("sh-install-dismissed")) {
      document.dispatchEvent(new CustomEvent("sh:installable"));
    }
  });
  window.ScentHunterPWA = {
    async install() {
      if (!deferred) return false;
      deferred.prompt();
      const choice = await deferred.userChoice;
      deferred = null;
      return choice.outcome === "accepted";
    },
    dismiss() { localStorage.setItem("sh-install-dismissed", "1"); deferred = null; }
  };
})();
