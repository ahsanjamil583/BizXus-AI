import test from "node:test";
import assert from "node:assert/strict";
import { parseChatMarkdown, inlineChatTokens, safeChatHref } from "../src/components/chat/chatMarkdown.js";
import { chatCartGroups, chatCartCount, boundedChatQuantity, matchesChatBasket } from "../src/components/chat/chatCartState.js";

test("AI markdown preserves headings, paragraphs, bold, lists and comparison tables", () => {
  const blocks = parseChatMarkdown("## Catalog\n\n**Price:** PKR 350\nAvailable today\n\n- Size: 60 ml\n- In stock\n\n1. Review\n2. Confirm\n\n| Product | Price |\n| --- | ---: |\n| Item A | 350 |\n| Item B | 290 |");
  assert.deepEqual(blocks.map(b => b.type), ["heading", "paragraph", "list", "list", "table"]);
  assert.deepEqual(inlineChatTokens(blocks[1].text)[0], {type:"strong", text:"Price:"});
  assert.equal(blocks[2].ordered, false);
  assert.equal(blocks[3].ordered, true);
  assert.deepEqual(blocks[4].rows, [["Item A","350"],["Item B","290"]]);
});
test("only safe explicit URL protocols are allowed", () => {
  for (const url of ["javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,evil", "vbscript:evil", "file:///etc/passwd", "//example.com", "https://example.com/\n", "https:\\evil", "https://"] ) assert.equal(safeChatHref(url), null, url);
  assert.equal(safeChatHref("https://example.com/help"), "https://example.com/help");
  assert.equal(safeChatHref("mailto:help@example.com"), "mailto:help@example.com");
  assert.ok(inlineChatTokens("[safe](https://example.com)").some(t => t.type === "link"));
  assert.ok(inlineChatTokens("[unsafe](javascript:alert(1))").every(t => t.type !== "link"));
});
test("raw HTML and fenced code are inert strings, not executable markup", () => {
  const html = '<img src=x onerror=alert(1)><script>alert(2)</script>';
  assert.deepEqual(inlineChatTokens(html), [{type:"text", text:html}]);
  assert.equal(parseChatMarkdown("```html\n"+html+"\n```")[0].text, html);
  assert.equal(parseChatMarkdown("").length, 0);
});
test("cart grouping respects business scope, line identity and currency", () => {
  const carts = [{tenantId:"A",itemsDetailed:[{id:"p",lineId:"a-red",quantity:2,unitPrice:100,currency:"PKR"},{id:"p",lineId:"a-blue",quantity:1,unitPrice:120,currency:"PKR"}]},{tenantId:"B",itemsDetailed:[{id:"q",lineId:"b",quantity:4,unitPrice:5,currency:"USD"}]},{tenantId:"C",itemsDetailed:[]}];
  const all = chatCartGroups(carts);
  assert.equal(all.length, 2);
  assert.equal(chatCartCount(all), 7);
  assert.equal(chatCartCount(chatCartGroups(carts,"A")), 3);
  assert.deepEqual(all[0].totals,{PKR:320});
  assert.deepEqual(all[1].totals,{USD:20});
  assert.deepEqual(all[0].lines.map(x=>x.lineId),["a-red","a-blue"]);
  assert.equal(chatCartCount(chatCartGroups(null)),0);
});
test("cart quantity controls obey existing 1–99 bounds", () => {
  assert.equal(boundedChatQuantity(0),1);
  assert.equal(boundedChatQuantity(100),99);
  assert.equal(boundedChatQuantity(2.9),2);
  assert.equal(boundedChatQuantity("invalid"),1);
});

test("stale chat readiness is not reused after a cart quantity or line change", () => {
  const carts = [{tenantId:"A",itemsDetailed:[{lineId:"red",quantity:2},{lineId:"blue",quantity:1}]}];
  const groups = chatCartGroups(carts, "A");
  assert.equal(matchesChatBasket(groups,{kind:"cart",lines:[{lineId:"blue",quantity:1},{lineId:"red",quantity:2}]}), true);
  assert.equal(matchesChatBasket(groups,{kind:"cart",lines:[{lineId:"blue",quantity:1},{lineId:"red",quantity:3}]}), false);
  assert.equal(matchesChatBasket([], {kind:"cart",lines:[{lineId:"red",quantity:2}]}), false);
});

test("restored cart contents do not revive stale AI readiness", () => {
  const lines = [{ id: "widget", lineId: "line", quantity: 2 }];
  const groups = [{ cartVersion: "new", lines }];
  const basket = { kind: "cart", cartVersion: "old", lines };
  assert.equal(matchesChatBasket(groups, basket), false);
  assert.equal(matchesChatBasket(groups, { ...basket, cartVersion: "new" }), true);
});
