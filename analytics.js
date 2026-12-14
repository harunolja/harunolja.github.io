/* Harunolja V10: Google Analytics 4, opt-in only. Public measurement ID. */
(function () {
  "use strict";
  const ID = "G-WZ2EMQ40VF";
  const DISABLE = "ga-disable-" + ID;
  const KEY = "harunolja.analytics-consent.v1";
  const MAX_AGE = 180 * 86400000;
  const ADS = {ad_storage:"denied", ad_user_data:"denied", ad_personalization:"denied"};
  const SITE = location.origin;
  const ALLOWED_PATH = /^\/(?:index\.html|detail\/[A-Za-z0-9_-]{1,100}\/?|region\/[a-z]+\/?|privacy\/?)?$/;
  let active = false, loaded = false, selected = null, choice = readChoice();
  // This flag is set before any Google JS is loaded.
  window[DISABLE] = true;
  function readChoice() {
    try {
      const data = JSON.parse(localStorage.getItem(KEY)||"null");
      if (data && ["yes","no"].includes(data.value) &&
          Number.isFinite(data.at) && Date.now() >= data.at &&
          Date.now()-data.at <= MAX_AGE) return data.value;
    } catch (_) {}
    return null;
  }
  function storeChoice(value) {
    choice = value;
    try { localStorage.setItem(KEY, JSON.stringify({value,at:Date.now()})); } catch (_) {}
  }
  function removeCookies() {
    // Clear only Analytics cookies, at the site's root path.
    try {
    const names = document.cookie.split(";").map(x=>x.trim().split("=")[0])
      .filter(x=>x === "_ga" || x === "_ga_"+ID.substring(2));
    for (const name of names) {
      document.cookie = name+"=; Max-Age=0; path=/; SameSite=Lax; Secure";
      document.cookie = name+"=; Max-Age=0; path=/; domain="+location.hostname+"; SameSite=Lax; Secure";
    }
    } catch (_) { /* Storage can be blocked by browser settings. */ }
  }
  function safeURL() {
    const p = location.pathname;
    return SITE + (ALLOWED_PATH.test(p) ? (p === "/index.html" ? "/" : p) : "/");
  }
  function safeReferrer() {
    if (!document.referrer) return "";
    try {
      const u = new URL(document.referrer);
      return ["http:","https:"].includes(u.protocol) ? u.origin+"/" : "";
    } catch (_) { return ""; }
  }
  function safeTitle(title) {
    return String(title||"하루놀자").replace(/[\r\n]/g," ").slice(0,150);
  }
  function pageFields() {
    return selected ? {page_location:SITE+"/detail/"+selected.id+"/",page_title:safeTitle(selected.title)+" | 하루놀자"} :
      {page_location:safeURL(),page_title:safeTitle(document.title)};
  }
  function sendPage() {
    if (!active || window[DISABLE]) return;
    const fields = {...pageFields(),page_referrer:safeReferrer()};
    window.gtag("set", fields);
    window.gtag("event","page_view",{...fields,send_to:ID});
  }
  function enable() {
    if (active || choice !== "yes") return;
    active = true;
    window[DISABLE] = false;
    if (!loaded) {
      // Basic consent mode: do not even download the external tag before opt-in.
      window.dataLayer = window.dataLayer || [];
      window.gtag = function(){ window.dataLayer.push(arguments); };
      window.gtag("consent","default",{...ADS,analytics_storage:"denied"});
      window.gtag("consent","update",{...ADS,analytics_storage:"granted"});
      window.gtag("js",new Date());
      window.gtag("config",ID,{
        ...pageFields(),page_referrer:safeReferrer(),send_page_view:false,
        allow_google_signals:false,allow_ad_personalization_signals:false,
        cookie_expires:30*86400,cookie_update:false
      });
      let script = document.createElement("script");
      script.async = true;
      script.referrerPolicy = "strict-origin";
      script.src = "https://www.googletagmanager.com/gtag/js?id="+encodeURIComponent(ID);
      script.onerror = function(){ /* A blocked tag must not interrupt site functionality. */ };
      document.head.appendChild(script);
      loaded = true;
    } else {
      window.gtag("consent","update",{...ADS,analytics_storage:"granted"});
    }
    sendPage();
  }
  function disable() {
    active = false;
    window[DISABLE] = true;
    if (loaded && typeof window.gtag === "function") {
      window.gtag("consent","update",{...ADS,analytics_storage:"denied"});
    }
    removeCookies();
  }
  // The application passes only public place ID and public listing title.
  // No free-text searches, visitor IDs, GPS coordinates, or itinerary/budget values.
  window.harunoljaAnalytics = {
    viewPlace(id,title) {
      if (!/^[A-Za-z0-9_-]{1,100}$/.test(String(id||""))) return;
      selected = {id:String(id),title:safeTitle(title)};
      sendPage();
    },
    leavePlace() {
      selected = null;
      if(active && !window[DISABLE]) window.gtag("set",{...pageFields(),page_referrer:safeReferrer()});
    },
    planCreated() {
      if(active && !window[DISABLE]) window.gtag("event","plan_created",{send_to:ID,...pageFields()});
    }
  };
  const existing = document.getElementById("detail");
  if (existing && existing.open && existing.dataset.analyticsId) {
    selected = /^[A-Za-z0-9_-]{1,100}$/.test(existing.dataset.analyticsId) ?
      {id:existing.dataset.analyticsId,title:safeTitle(existing.dataset.analyticsTitle)} : null;
  }

  // Non-modal, accessible choice. Both choices have the same prominence.
  const style = document.createElement("style");
  style.textContent = `
  #harunolja-consent{position:fixed;z-index:90;left:16px;bottom:16px;width:min(430px,calc(100% - 32px));padding:19px;border:1px solid #cbdccc;border-radius:16px;background:#fff;color:#203c34;box-shadow:0 8px 28px #203c3424;font:14px/1.5 system-ui,-apple-system,"Noto Sans KR",sans-serif;text-align:left}
  #harunolja-consent[hidden]{display:none!important}#harunolja-consent h2{font-size:17px;line-height:1.4;letter-spacing:-.4px;margin:0 0 8px}#harunolja-consent p{font-size:13px;margin:0 0 10px;color:#465b51}
  #harunolja-consent a{color:#17684e;text-decoration:underline}.haru-consent-actions{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px}
  #harunolja-consent button{font:inherit;font-weight:750;cursor:pointer;background:#f0f5ed;color:#17684e;border:1px solid #cbdccc;padding:11px 8px;border-radius:9px}
  #harunolja-consent button:focus-visible,.haru-consent-settings:focus-visible{outline:3px solid #a0bd74;outline-offset:2px}
  .haru-consent-settings{font:inherit;background:none;border:0;padding:3px 0;color:#17684e;text-decoration:underline;cursor:pointer}
  @media(max-width:590px){#harunolja-consent{left:10px;bottom:10px;width:calc(100% - 20px);padding:15px}}
  `;
  document.head.appendChild(style);
  const panel = document.createElement("section");
  panel.id = "harunolja-consent";
  panel.setAttribute("aria-labelledby","haru-consent-title");
  panel.innerHTML = '<h2 id="haru-consent-title">방문 통계 수집에 동의하시겠어요?</h2><p>하루놀자 개선을 위해 Google 애널리틱스로 방문 페이지와 이용 행동을 분석합니다. 선택하지 않거나 거부해도 모든 기능을 이용할 수 있어요.</p><a href="/privacy/">통계 수집 안내</a><div class="haru-consent-actions"><button type="button" data-choice="no">거부</button><button type="button" data-choice="yes">동의</button></div>';
  panel.hidden = choice !== null;
  document.body.appendChild(panel);
  const settings = document.createElement("button");
  settings.type = "button";
  settings.className = "haru-consent-settings";
  settings.textContent = "통계 수집 설정";
  settings.setAttribute("aria-controls",panel.id);
  settings.onclick = ()=>{panel.hidden=false;panel.querySelector("button").focus();};
  const footer = document.querySelector("footer .wrap") || document.querySelector("footer");
  if (footer) footer.appendChild(settings);
  else document.body.appendChild(settings);
  const notice = document.querySelector("[data-haru-consent-settings]");
  if (notice) notice.addEventListener("click",()=>settings.click());
  panel.addEventListener("click",function(event){
    const button=event.target.closest("button[data-choice]");
    if(!button) return;
    storeChoice(button.dataset.choice);
    panel.hidden = true;
    if(choice === "yes") enable(); else disable();
    settings.focus({preventScroll:true});
  });
  window.addEventListener("storage",function(event){
    if(event.key !== KEY && event.key !== null) return;
    choice=readChoice();
    if (choice === "yes") enable(); else disable();
    panel.hidden=choice!==null;
  });
  if (choice==="yes") enable();
  else removeCookies();
})();
