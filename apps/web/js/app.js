let S,
  tab = "approvals",
  open = null,
  timer,
  armed,
  busy = false,
  session = Session.get();
const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
const get = (id) => S.videos.find((v) => v.id === id);
const toast = (m) => {
  clearTimeout(timer);
  $("#toast").text(m).removeClass("hidden");
  timer = setTimeout(() => $("#toast").addClass("hidden"), 2800);
};
const ICONS = {
  approvals: "M9 12l2 2 4-4M12 3a9 9 0 100 18 9 9 0 000-18z",
  pipeline: "M4 4h4v16H4zM10 4h4v10h-4zM16 4h4v13h-4z",
  insights: "M4 20V10M10 20V4M16 20v-7M21 20H3",
  setup: "M4 7h16M4 17h16M9 4v6M15 14v6",
};
const icon = (k) =>
  '<svg class="w-5 h-5 flex-none" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><path d="' +
  ICONS[k] +
  '"/></svg>';

VIEWS.profile = () => [
  "Your profile",
  '<dl class="bg-card border border-line rounded-xl p-4 max-w-md space-y-3">' +
    [
      ["Name", "name"],
      ["Email", "email"],
      ["Role", "role"],
    ]
      .map(
        ([l, k]) =>
          '<div><dt class="text-mute">' +
          l +
          '</dt><dd class="font-bold">' +
          esc(session.user[k]) +
          "</dd></div>",
      )
      .join("") +
    "</dl>",
];
const stats = () => {
  const n = (re) => S.videos.filter((v) => re.test(v.status)).length;
  return (
    '<dl class="grid grid-cols-2 lg:grid-cols-4 gap-px bg-line border border-line rounded-xl overflow-hidden mb-6">' +
    [
      ["Waiting for you", n(/^(idea|approved|produced|blocked)$/)],
      ["In production", n(/^scripted$/)],
      ["Published", n(/^(published|analyzed)$/)],
      ["Spent", "$" + S.videos.reduce((t, v) => t + v.cost, 0).toFixed(2)],
    ]
      .map(
        ([l, x]) =>
          '<div class="bg-card p-3"><dt class="text-mute">' +
          l +
          '</dt><dd class="text-xl font-bold">' +
          x +
          "</dd></div>",
      )
      .join("") +
    "</dl>"
  );
};

function render() {
  const [h, body] = VIEWS[tab]();
  $("#heading").html(h);
  $("#view").html((tab === "approvals" ? stats() : "") + body);
  $("#nav").html(
    Object.entries(TABS)
      .map(
        ([k, l]) =>
          '<button class="item ' +
          (k === tab ? "on" : "text-mute") +
          '" data-act="tab" data-tab="' +
          k +
          '" title="' +
          l +
          '" aria-label="' +
          l +
          '">' +
          icon(k) +
          '<span class="label">' +
          l +
          "</span></button>",
      )
      .join(""),
  );
  if (tab === "insights") calc();
  if (open && open !== "new") {
    const v = get(open),
      o = $("#detail details").prop("open"),
      $s = $("#script");
    const unsaved =
      $s.length && $s.val() !== $s.prop("defaultValue") ? $s.val() : null;
    $("#detail").html(detail(v));
    $("#detail details").prop("open", !!o);
    if (unsaved !== null) $("#script").val(unsaved);
  }
}
async function run(fn, msg) {
  if (busy) return false;
  busy = true;
  try {
    await fn();
    S = await Api.getState();
    render();
    const m = typeof msg === "function" ? msg() : msg;
    if (m) toast(m);
    return true;
  } catch (e) {
    toast(e.message);
    if (S) render();
    return false;
  } finally {
    busy = false;
  }
}
async function enter() {
  $("#login").addClass("hidden");
  $("#app").removeClass("hidden");
  const u = session.user,
    initials = u.name
      .split(" ")
      .map((w) => w[0])
      .join("");
  $(".initials").text(initials);
  $("#uname").text(u.name);
  $("#uinfo").html(
    '<b class="block">' +
      esc(u.name) +
      '</b><span class="text-mute">' +
      esc(u.email) +
      "</span>",
  );
  S = await Api.getState();
  render();
}
async function signIn() {
  try {
    session = await Api.login({
      email: $("#email").val().trim(),
      password: $("#password").val(),
    });
    Session.set(session);
    $("#password").val("");
    $("#error").text("");
    await enter();
  } catch (e) {
    $("#error").text(e.message);
  }
}
const show = () => {
  $("#drawer").removeClass("hidden");
  $("body").css("overflow", "hidden");
  $("#drawer button").first().trigger("focus");
};
const hide = () => {
  open = null;
  $("#drawer").addClass("hidden");
  $("#detail").empty();
  $("body").css("overflow", "");
};
const mobile = () => matchMedia("(max-width:767px)").matches;

$(function () {
  try {
    $("body").toggleClass(
      "nav-mini",
      localStorage.getItem("leo-nav") === "mini",
    );
  } catch (e) {}
  $(document).on("click", "[data-act]", function () {
    const $b = $(this),
      a = $b.attr("data-act"),
      v = S && get($b.attr("data-id") || open);
    const send = (name, body, msg) =>
      run(() => Api.action(v.id, name, { revision: v.rev, ...body }), msg);
    if (a !== "menu") $("#menu").addClass("hidden");
    switch (a) {
      case "login":
        signIn();
        break;
      case "logout":
        Session.clear();
        session = null;
        S = null;
        hide();
        tab = "approvals";
        $("#app").addClass("hidden");
        $("#login").removeClass("hidden");
        break;
      case "menu":
        $("#menu").toggleClass("hidden");
        break;
      case "theme": {
        const r = document.documentElement,
          dark = r.dataset.theme
            ? r.dataset.theme === "dark"
            : matchMedia("(prefers-color-scheme:dark)").matches;
        r.dataset.theme = dark ? "light" : "dark";
        break;
      }
      case "navtoggle":
        if (mobile()) $("body").toggleClass("nav-open");
        else {
          $("body").toggleClass("nav-mini");
          try {
            localStorage.setItem(
              "leo-nav",
              $("body").hasClass("nav-mini") ? "mini" : "full",
            );
          } catch (e) {}
        }
        break;
      case "scrim":
        $("body").removeClass("nav-open");
        break;
      case "profile":
        tab = "profile";
        render();
        break;
      case "tab":
        tab = $b.attr("data-tab");
        $("body").removeClass("nav-open");
        render();
        break;
      case "open":
        open = $b.attr("data-id");
        $("#detail").empty();
        render();
        show();
        break;
      case "close":
        hide();
        break;
      case "new":
        open = "new";
        $("#detail").html(
          '<h2 class="text-lg font-bold mb-3">New idea</h2><label class="block mb-3">Topic or hook<input id="topic" class="field" maxlength="90"></label><label class="block mb-3">Series<input id="series" class="field" value="how-to"></label>' +
            act("create", "Add idea"),
        );
        show();
        break;
      case "create":
        run(
          () =>
            Api.createVideo({
              title: $("#topic").val().trim(),
              series: $("#series").val().trim(),
            }),
          "Idea added",
        ).then((ok) => ok && hide());
        break;
      case "g1":
        send("approve-idea", {}, "Idea approved. It moved to Script.");
        break;
      case "reject":
        if (armed !== v.id) {
          armed = v.id;
          $b.text("Tap again to reject");
        } else {
          armed = null;
          send("reject", {}, "Idea rejected");
        }
        break;
      case "draft":
        send("draft", {}, "Sample draft created");
        break;
      case "g2":
        send("approve-script", {}, "Script approved. It moved to Production.");
        break;
      case "produce":
        send("produce", {}, () =>
          get(v.id).status === "blocked"
            ? "Blocked: over the cost limit"
            : "Sample render completed",
        );
        break;
      case "g3":
        send(
          "record-post",
          { channel: $("#ch").val(), post_id: $("#pid").val().trim() },
          "Post recorded",
        );
        break;
      case "metrics": {
        const m = {};
        ["views", "early_hold_pct", "avg_watch_pct", "shares"].forEach((k) => {
          const x = $("#" + k).val();
          m[k] = x === "" ? null : +x;
        });
        send("metrics", m, "Metrics saved");
        break;
      }
      case "edit": {
        const text = $("#script").val();
        $("#script").prop("defaultValue", text);
        send("script", { text }, "Saved. Review the script again.");
        break;
      }
      case "variant":
        send(
          "variant",
          { segment: $b.attr("data-seg") },
          "Variant added to Script",
        );
        break;
      case "setup":
        run(
          () =>
            Api.saveSettings({
              goal: $("#goal").val(),
              limit: Math.max(0, +$("#limit").val() || 0),
            }),
          "Settings saved",
        );
        break;
      case "reset":
        if (armed !== "reset") {
          armed = "reset";
          $b.text("Tap again to reset");
        } else {
          armed = null;
          run(() => Api.reset(), "Demo data reset");
        }
        break;
      case "copy":
        navigator.clipboard?.writeText($("#json").text()).then(
          () => toast("JSON copied"),
          () => toast("Select the text to copy it."),
        );
        break;
    }
  });
  $(document).on("change", ".chk", function () {
    const v = get(open),
      index = $(this).data("i"),
      value = this.checked;
    run(() => Api.action(v.id, "check", { revision: v.rev, index, value }));
  });
  $(document).on("input", ".calc", calc);
  $(document).on("keydown", (e) => {
    if (e.key === "Escape") {
      hide();
      $("#menu").addClass("hidden");
      $("body").removeClass("nav-open");
    }
  });
  $("#email,#password").on("keydown", (e) => {
    if (e.key === "Enter") signIn();
  });
  $("#drawer").on("click", function (e) {
    if (e.target === this) hide();
  });
  if (session) enter();
});
