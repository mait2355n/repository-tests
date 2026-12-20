// verify.py から起動する。専用プロファイルの Chrome と匿名パイプで通信する。
import {spawn} from "node:child_process";
import {readFileSync} from "node:fs";
import {once} from "node:events";
import assert from "node:assert/strict";

const [chrome, temp, url] = process.argv.slice(2);
const source = JSON.parse(readFileSync(0, "utf8"));
const result = {node:process.version, launch:"failed", views:[]};
const browser = spawn(chrome, [
  "--headless=new", "--remote-debugging-pipe", "--user-data-dir=" + temp + "/profile",
  "--no-first-run", "--no-default-browser-check", "--disable-background-networking",
  "--disable-component-update", "--disable-extensions", "--disable-sync", "--disable-default-apps",
  "--host-resolver-rules=MAP * ~NOTFOUND", "--disable-crash-reporter", "about:blank"
], {stdio:["ignore", "ignore", "pipe", "pipe", "pipe"]});
const closed = once(browser, "close").catch(() => {});
const requests = new Map(), errors = [];
let serial = 0, sessionId, buffer = "", diagnostic = "";
browser.stderr.setEncoding("utf8").on("data", line => diagnostic = (diagnostic + line).slice(-500));
browser.stdio[4].setEncoding("utf8").on("data", part => {
  const chunks = (buffer + part).split("\0");
  buffer = chunks.pop();
  for (const line of chunks) {
    const packet = JSON.parse(line);
    const handler = requests.get(packet.id);
    if (handler) {
      requests.delete(packet.id);
      if (packet.error) handler.reject(new Error(packet.error.message));
      else handler.resolve(packet.result);
    }
    if (packet.method === "Runtime.exceptionThrown")
      errors.push(packet.params.exceptionDetails.exception?.description || packet.params.exceptionDetails.text);
    if (packet.method === "Network.requestWillBeSent" && packet.params.request.url.split("#")[0] !== url)
      errors.push("別の資源を要求した");
  }
});
function stop(error) {
  for (const {reject} of requests.values()) reject(error);
  requests.clear();
}
browser.once("error", stop);
browser.stdio[3].on("error", stop);
browser.once("exit", () => stop(new Error("Chromeが終了した。 " + diagnostic)));
function send(method, params = {}, channel = sessionId) {
  return new Promise((resolve, reject) => {
    const id = ++serial;
    requests.set(id, {resolve, reject});
    browser.stdio[3].write(JSON.stringify({id, method, params, sessionId:channel}) + "\0");
  });
}
async function evaluate(expression) {
  const response = await send("Runtime.evaluate", {expression, returnByValue:true, awaitPromise:true});
  if (response.exceptionDetails) throw new Error(response.exceptionDetails.exception?.description || response.exceptionDetails.text);
  return response.result.value;
}
async function press(key, keyCode) {
  for (const type of ["rawKeyDown", "keyUp"])
    await send("Input.dispatchKeyEvent", {type, key, code:key, windowsVirtualKeyCode:keyCode});
}

// 入力JSONの各欄と表示を独立に照合する。文字の一致だけで非表示の項目を通さない。
function inspect({entries, cases}) {
  const element = selector => document.querySelector(selector);
  const visible = node => node && node.getClientRects().length && getComputedStyle(node).visibility === "visible";
  function check(ok, message) {
    if (!ok) throw new Error(message);
  }
  const all = selector => [...document.querySelectorAll(selector)];
  const lookup = id => document.getElementById(id);
  const mode = kind => element('#switch a[href="#' + kind + '"]').click();
  const go = id => element('#list a[href="#' + id + '"]').click();
  const fits = id => check(document.documentElement.scrollWidth <= innerWidth, id + " 横にはみ出した");
  const target = id => {
    const node = lookup(id);
    check(visible(node) && all("article").filter(visible).length === 1, id + " の表示");
    check(element("#list [aria-current]")?.hash === "#" + id, id + " の選択位置");
    fits(id);
    return node;
  };
  function field(node, selector, value) {
    const part = node.querySelector(selector);
    check(visible(part) && part.textContent === value.replace(/\r\n?/g, "\n"), node.id + " " + selector);
    check(part.scrollWidth <= part.clientWidth + 1 || !part.clientWidth, node.id + " 折返し " + selector);
  }
  const terms = new Map(entries.map(e => [e.key, e]));
  let links = 0;
  function related(node, ids) {
    const anchors = [...node.querySelectorAll("a")];
    check(anchors.length === ids.length, node.id + " 参照件数");
    anchors.forEach((a, i) => {
      const id = ids[i];
      check(visible(a) && a.hash === "#" + id && lookup(id), node.id + " 参照先 " + id);
      const key = id.slice(5);
      if (id.startsWith("term-")) {
        const term = terms.get(key);
        field(a, "strong", term.term);
        field(a, "code", term.symbol);
        field(a, "span", term.meaning);
      } else {
        const item = cases.find(c => c.key === key);
        field(a, "strong", item.title);
        field(a, "small", item.kind);
      }
      links++;
    });
  }
  function filters(kind, rows, property) {
    mode(kind);
    const filter = lookup("filter");
    const groups = new Set(rows.map(row => row[property]));
    check(visible(filter) && filter.options.length === groups.size + 1, "分類数");
    for (const group of groups) {
      filter.value = group;
      filter.dispatchEvent(new Event("change"));
      const actual = all("#list a").map(a => a.hash);
      const expected = rows.filter(r => r[property] === group).map(r => "#" + kind + "-" + r.key);
      check(JSON.stringify(actual) === JSON.stringify(expected), group + " 絞り込み");
      fits(group);
    }
    lookup("reset").click();
    check(all("#list a").length === rows.length, kind + " 一覧");
  }
  function search(value) {
    const query = lookup("query");
    query.value = value;
    query.dispatchEvent(new Event("input"));
  }
  check(all("article").length === entries.length + cases.length, "収録件数");
  filters("term", entries, "group");
  search("NO_MATCH_" + "x".repeat(200));
  check(visible(lookup("empty")) && !all("article").some(visible), "該当なし");
  lookup("elsewhere").click();
  check(lookup("query").value.includes("NO_MATCH_") && element("#switch [aria-current]").hash === "#case", "別の一覧で検索");
  lookup("elsewhere").click();
  search(entries[0].symbol.toLowerCase());
  check(element('#list a[href="#term-' + entries[0].key + '"]'), "Lean名検索");
  lookup("reset").click();
  for (const e of entries) {
    go("term-" + e.key);
    const node = target("term-" + e.key);
    field(node, "h2", e.term);
    field(node, ".category", e.group);
    for (const k of ["symbol", "meaning", "limit", "example"]) field(node, "." + k, e[k]);
    related(node, e.related.map(k => "term-" + k).concat(
      cases.filter(c => c.terms.includes(e.key)).map(c => "case-" + c.key)));
    lookup("return").click();
  }
  filters("case", cases, "kind");
  for (const c of cases) {
    go("case-" + c.key);
    const node = target("case-" + c.key);
    field(node, "h2", c.title);
    field(node, ".category", c.kind);
    for (const k of ["given", "result", "why"]) field(node, "." + k, c[k]);
    related(node, c.terms.map(k => "term-" + k));
    lookup("return").click();
  }
  const c = cases.find(item => item.terms.length);
  if (c) {
    search(c.title);
    go("case-" + c.key);
    const first = c.terms[0];
    target("case-" + c.key).querySelector("a").click();
    target("term-" + first).querySelector('a[href="#case-' + c.key + '"]').click();
    target("case-" + c.key);
    lookup("return").click();
  }
  mode("term");
  const from = entries.find(e => e.related.length);
  if (from) {
    go("term-" + from.key);
    target("term-" + from.key).querySelector("a").click();
    target("term-" + from.related[0]);
    lookup("return").click();
  }
  search(entries[0].term);
  check(element("#list a")?.hash === "#term-" + entries[0].key, "用語名の検索");
  lookup("query").focus();
  return {width:innerWidth, terms:entries.length, cases:cases.length, links};
}

const timeout = setTimeout(() => browser.kill("SIGKILL"), 65000);
try {
  const info = await send("Browser.getVersion");
  result.launch = "ok";
  result.browser = info.product;
  const {targetId} = await send("Target.createTarget", {url:"about:blank"});
  ({sessionId} = await send("Target.attachToTarget", {targetId, flatten:true}));
  await send("Page.enable");
  await send("Runtime.enable");
  await send("Network.enable");
  for (const [width, height] of [[1280,900],[360,800]]) {
    await send("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor:1, mobile:width < 700});
    const page = await send("Page.navigate", {url});
    assert.ok(!page.errorText, page.errorText);
    await evaluate('new Promise(resolve => document.readyState === "complete" ? resolve(true) : addEventListener("load", () => resolve(true), {once:true}))');
    const view = await evaluate("(" + inspect + ")(" + JSON.stringify(source) + ")");
    assert.equal(view.width, width);
    await press("Tab",9);
    assert.equal(await evaluate("document.activeElement.id"), "filter", "Tab で絞り込みに移動できない");
    await evaluate('document.getElementById("query").focus()');
    await press("Enter",13);
    assert.equal(await evaluate("document.activeElement.id"), "term-" + source.entries[0].key);
    assert.deepEqual(errors, []);
    result.views.push({...view, keyboard:"ok"});
  }
} catch (error) {
  result.error = error.message;
  process.exitCode = 1;
} finally {
  if (browser.pid && browser.exitCode === null && browser.signalCode === null) {
    sessionId = undefined;
    await send("Browser.close").catch(() => browser.kill());
  }
  await closed;
  clearTimeout(timeout);
  process.stdout.write(JSON.stringify(result) + "\n");
}
