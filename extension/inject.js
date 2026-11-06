// inject.js —— MAIN world（页面上下文），唯一职责：钩住页面自己发出的 fetch / XHR，
// 截获 TikTok Shop 接口返回的 JSON，原样转发给隔离世界的 content.js。
// 这里不解析业务字段、不碰任何登录态/Cookie，也不访问扩展 API（MAIN world 无该权限）。
(() => {
  if (window.__tkShopInjector) return;
  window.__tkShopInjector = true;

  const CHANNEL = "__tkshop_inject__";

  function looksProductish(text) {
    // 粗筛：只有可能含商品数据的响应才转发，避免把埋点/配置 JSON 也传来传去。
    if (!text || text.length > 4_000_000) return false;
    return /"(price|sale_price|min_sku_price|max_sku_price|sold_count|sales_count|product_id|product_info|cover_url|score|review_count)"/i.test(text);
  }

  function forward(url, text) {
    if (!looksProductish(text)) return;
    let body;
    try {
      body = JSON.parse(text);
    } catch (_) {
      return; // 非纯 JSON（如 jsonp / 带前缀），交给 DOM 兜底
    }
    try {
      window.postMessage({ [CHANNEL]: true, kind: "raw", url: String(url || ""), body }, "*");
    } catch (_) {
      /* 无法结构化克隆时静默丢弃 */
    }
  }

  // ---- 包装 fetch ----
  const nativeFetch = window.fetch;
  if (typeof nativeFetch === "function") {
    window.fetch = async function (...args) {
      const resp = await nativeFetch.apply(this, args);
      try {
        const url = (args && (typeof args[0] === "string" ? args[0] : args[0] && args[0].url)) || resp.url;
        if (url && /shop\.tiktok\.com/i.test(url)) {
          const clone = resp.clone();
          clone.text().then((t) => forward(url, t)).catch(() => {});
        }
      } catch (_) {
        /* 忽略钩子内部异常，绝不影响页面正常请求 */
      }
      return resp;
    };
  }

  // ---- 包装 XMLHttpRequest ----
  const NativeXHR = window.XMLHttpRequest;
  if (NativeXHR) {
    const nativeOpen = NativeXHR.prototype.open;
    const nativeSend = NativeXHR.prototype.send;
    NativeXHR.prototype.open = function (method, url, ...rest) {
      this.__tkUrl = url;
      return nativeOpen.call(this, method, url, ...rest);
    };
    NativeXHR.prototype.send = function (...args) {
      const xhr = this;
      xhr.addEventListener("load", function () {
        try {
          const url = xhr.__tkUrl || xhr.responseURL;
          if (url && /shop\.tiktok\.com/i.test(url) && (xhr.responseType === "" || xhr.responseType === "text")) {
            forward(url, xhr.responseText);
          }
        } catch (_) {
          /* 忽略 */
        }
      });
      return nativeSend.apply(this, args);
    };
  }
})();
