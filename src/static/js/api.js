/* api.js - 请求封装：Token 管理、JSON 请求、SSE 流式读取、工具函数 */
"use strict";

const API = {
  TOKEN_KEY: "dsh_api_token",

  token() {
    return localStorage.getItem(this.TOKEN_KEY) || "";
  },

  setToken(t) {
    localStorage.setItem(this.TOKEN_KEY, t || "");
  },

  headers(json = true) {
    const h = {};
    if (json) h["Content-Type"] = "application/json";
    const t = this.token();
    if (t) h["X-API-Token"] = t;
    return h;
  },

  errorMessage(error) {
    if (!error) return "未知错误";
    if (typeof error === "string") return error;
    return [error.message || error.code || "请求失败", error.recovery_action].filter(Boolean).join("；");
  },

  async response(url, options = {}) {
    const res = await fetch(url, options);
    if (!res.ok) {
      let msg = "HTTP " + res.status;
      try {
        const j = await res.json();
        if (j && (j.error || j.message)) msg = this.errorMessage(j.error || j.message);
      } catch (e) { /* 忽略非 JSON 错误体 */ }
      const err = new Error(msg);
      err.status = res.status;
      if (res.status === 401) {
        err.needToken = true;
        err.message = this.token()
          ? "服务端 Token 未通过：可能已在服务端变更，请到「设置 → 输入服务端 Token」重新连接"
          : "服务端已启用 Token：请到「设置 → 输入服务端 Token」填入后连接（本机使用可留空服务端 Token）";
      }
      throw err;
    }
    return res;
  },

  async json(url, options = {}) {
    return (await this.response(url, options)).json();
  },

  async blob(url, options = {}) {
    const target = new URL(url, location.origin);
    if (target.origin !== location.origin || !target.pathname.startsWith("/reports/") || target.search) {
      throw new Error("无效的报告地址，请刷新报告列表");
    }
    return (await this.response(target.href, {
      ...options, headers: this.headers(false), cache: "no-store", redirect: "error",
    })).blob();
  },

  get(url) {
    return this.json(url, { headers: this.headers(false) });
  },

  post(url, body) {
    return this.json(url, { method: "POST", headers: this.headers(), body: JSON.stringify(body || {}) });
  },

  del(url) {
    return this.json(url, { method: "DELETE", headers: this.headers(false) });
  },

  /**
   * POST 并消费 SSE 流。
   * 事件格式：data: {"delta": "..."} / {"error": "..."} / {"done": true}
   */
  async stream(url, body, { onDelta, onDone, onError, onContext } = {}) {
    let errored = false;
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: this.headers(),
        body: JSON.stringify(body || {}),
      });
      if (!res.ok) {
        let msg = "HTTP " + res.status;
        try {
          const j = await res.json();
          if (j && j.error) msg = j.error;
        } catch (e) { /* 忽略 */ }
        throw new Error(msg);
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf("\n\n")) >= 0) {
          const raw = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          const line = raw.split("\n").find((l) => l.startsWith("data:"));
          if (!line) continue;
          let payload;
          try {
            payload = JSON.parse(line.slice(5).trim());
          } catch (e) {
            continue;
          }
          if (payload.error) {
            errored = true;
            if (onError) onError(payload.error);
            return;
          }
          if (payload.context && onContext) onContext(payload.context);
          if (payload.done) {
            if (onDone) onDone(payload);
            return;
          }
          if (payload.delta && onDelta) onDelta(payload.delta);
        }
      }
      if (onDone && !errored) onDone({});
    } catch (e) {
      if (onError) onError(e.message);
    }
  },

  esc(s) {
    return (s ?? "").toString().replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[ch]));
  },

  /** 行内 SVG 图标（sprite 定义在页面模板中） */
  icon(name, cls = "") {
    return `<svg class="icon${cls ? " " + cls : ""}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  },

  /** 只允许 http/https 外链，避免 javascript: 等协议进入 href */
  safeUrl(url) {
    try {
      const u = new URL(String(url || ""), location.origin);
      return u.protocol === "http:" || u.protocol === "https:" ? u.href : "";
    } catch (e) {
      return "";
    }
  },

  scoreClass(score) {
    const n = Number(score || 0);
    return n >= 8 ? "high" : n >= 6 ? "mid" : "low";
  },

  casZoneLabel(zone) {
    const value = Number(zone);
    return Number.isInteger(value) && value >= 1 && value <= 4 ? `${value}区` : "";
  },

  /**
   * 清洗学术文献标题中的 LaTeX 数学格式及特殊标记（如 APS 期刊中的 ${\mathrm{PbZrO}}_{3}$ 等）
   */
  cleanTitle(raw) {
    if (!raw) return "";
    let s = String(raw);
    // 1. 处理常见化学式/数学 LaTeX：${\mathrm{PbZrO}}_{3}$ -> PbZrO₃
    // 剥离 ${\mathrm{...}} -> ...
    s = s.replace(/\$\s*\{\s*\\mathrm\{([^}]+)\}\s*\}\s*(\^|\_)?(\{?[^}$]*\}?)?\s*\$/g, (m, chem, subsup, val) => {
      let cleanVal = (val || "").replace(/[{}]/g, "");
      return chem + cleanVal;
    });
    // 剥离普通的 $\mathrm{...}$ 或 $...$
    s = s.replace(/\$\s*\\mathrm\{([^}]+)\}\s*\$/g, "$1");
    s = s.replace(/\$([^\$]+)\$/g, (m, inner) => {
      return inner.replace(/\\mathrm\{([^}]+)\}/g, "$1").replace(/[{}]/g, "");
    });
    // 移除剩余裸露的 \mathrm{...}、\mathit{...}、\mathbf{...}
    s = s.replace(/\\math[a-z]+\{([^}]+)\}/g, "$1");
    // 移除多余的花括号
    s = s.replace(/_\{([^}]+)\}/g, "$1").replace(/\^\{([^}]+)\}/g, "$1");
    // 压缩多余空格
    return s.replace(/\s+/g, " ").trim();
  },
};
