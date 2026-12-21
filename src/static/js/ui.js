/* ui.js - 轻提示、确认对话框与焦点管理（无依赖） */
"use strict";

const UI = {
  _toastTimer: null,

  toast(message, kind = "info", duration = 2800) {
    let el = document.getElementById("toastBar");
    if (!el) {
      el = document.createElement("div");
      el.id = "toastBar";
      el.className = "toast";
      el.setAttribute("role", "status");
      el.setAttribute("aria-live", "polite");
      document.body.appendChild(el);
    }
    el.textContent = String(message ?? "");
    el.className = "toast" + (kind && kind !== "info" ? " " + kind : "");
    // 重置过渡，连续调用时也能看到反馈
    void el.offsetWidth;
    el.classList.add("show");
    clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => el.classList.remove("show"), duration);
  },

  _mount(dialog, onClose) {
    const overlay = document.createElement("div");
    overlay.className = "modal-overlay";
    overlay.appendChild(dialog);
    document.body.appendChild(overlay);

    const previous = document.activeElement;
    const focusables = () => [...dialog.querySelectorAll(
      "button, [href], input, select, textarea, [tabindex]:not([tabindex='-1'])"
    )].filter((el) => !el.disabled && el.offsetParent !== null);

    const close = (value) => {
      document.removeEventListener("keydown", onKeydown, true);
      overlay.remove();
      if (previous && typeof previous.focus === "function") previous.focus();
      onClose(value);
    };

    const onKeydown = (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopImmediatePropagation();
        close(null);
        return;
      }
      if (event.key !== "Tab") return;
      const items = focusables();
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    overlay.addEventListener("mousedown", (event) => {
      if (event.target === overlay) close(null);
    });
    document.addEventListener("keydown", onKeydown, true);

    const items = focusables();
    if (items.length) items[0].focus();
    return close;
  },

  confirm({
    title = "确认操作",
    message = "",
    confirmText = "确定",
    cancelText = "取消",
    danger = false,
  } = {}) {
    return new Promise((resolve) => {
      const dialog = document.createElement("div");
      dialog.className = "dialog";
      dialog.setAttribute("role", "alertdialog");
      dialog.setAttribute("aria-modal", "true");

      const heading = document.createElement("h3");
      heading.textContent = title;
      const body = document.createElement("p");
      body.textContent = message;
      const actions = document.createElement("div");
      actions.className = "dialog-actions";

      const cancel = document.createElement("button");
      cancel.type = "button";
      cancel.className = "secondary";
      cancel.textContent = cancelText;
      const confirm = document.createElement("button");
      confirm.type = "button";
      confirm.className = danger ? "danger" : "";
      confirm.textContent = confirmText;

      actions.append(cancel, confirm);
      dialog.append(heading, body, actions);

      const close = this._mount(dialog, (value) => resolve(value === true));
      (danger ? cancel : confirm).focus();
      cancel.addEventListener("click", () => close(false));
      confirm.addEventListener("click", () => close(true));
    });
  },

  prompt({
    title = "输入内容",
    message = "",
    placeholder = "",
    value = "",
    confirmText = "确定",
    cancelText = "取消",
  } = {}) {
    return new Promise((resolve) => {
      const dialog = document.createElement("div");
      dialog.className = "dialog";
      dialog.setAttribute("role", "dialog");
      dialog.setAttribute("aria-modal", "true");

      const heading = document.createElement("h3");
      heading.textContent = title;
      const body = document.createElement("p");
      body.textContent = message;
      const input = document.createElement("input");
      input.type = "text";
      input.placeholder = placeholder;
      input.value = value;
      input.setAttribute("aria-label", title);

      const actions = document.createElement("div");
      actions.className = "dialog-actions";
      const cancel = document.createElement("button");
      cancel.type = "button";
      cancel.className = "secondary";
      cancel.textContent = cancelText;
      const confirm = document.createElement("button");
      confirm.type = "button";
      confirm.textContent = confirmText;
      actions.append(cancel, confirm);

      dialog.append(heading, body, input, actions);

      const close = this._mount(dialog, (result) => resolve(result === true ? input.value : null));
      cancel.addEventListener("click", () => close(false));
      confirm.addEventListener("click", () => close(true));
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          close(true);
        }
      });
      input.focus();
      input.select();
    });
  },
};
