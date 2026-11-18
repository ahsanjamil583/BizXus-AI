import assert from "node:assert/strict";
import test from "node:test";
import { isPublicStorefront, openStorefrontPreview, previewReturnPath, storefrontEntryPath, storefrontPath } from "../src/utils/storefrontPaths.js";

test("only active, published, publicly visible businesses use a live entry URL", () => {
  const business = { slug: "saved-shop", status: "active", websiteStatus: "published", settings: { publicVisibility: true } };
  assert.equal(isPublicStorefront(business), true);
  assert.equal(storefrontEntryPath(business), "/businesses/saved-shop");
  for (const changes of [{ status: "draft" }, { websiteStatus: "pending_review" }, { websiteStatus: "rejected" }, { websiteStatus: "unpublished" }, { settings: { publicVisibility: false } }]) {
    assert.equal(storefrontEntryPath({ ...business, ...changes }), "/preview/businesses/saved-shop");
  }
});

test("preview navigation stays in its own namespace, including item details", () => {
  const preview = { slug: "saved-shop", previewMode: true };
  for (const suffix of ["", "/items", "/services", "/about", "/contact", "/items/0123456789abcdef01234567"]) {
    assert.equal(storefrontPath(preview, suffix), "/preview/businesses/saved-shop" + suffix);
  }
});

test("login return paths reject external URLs, actions outside preview, queries and traversal", () => {
  assert.equal(previewReturnPath("/preview/businesses/saved-shop/contact"), "/preview/businesses/saved-shop/contact");
  for (const path of ["https://elsewhere.test", "//elsewhere.test", "/admin", "/preview/businesses/..", "/preview/businesses/%2f%2fhost", "/preview/businesses/saved-shop?access_token=secret"]) {
    assert.equal(previewReturnPath(path), null);
  }
});

test("new-tab preview creates a same-origin blank session then severs its opener", () => {
  const actions = [];
  const tab = { opener: "original", location: { replace: (url) => actions.push(["navigate", url]) } };
  const host = { location: { origin: "http://localhost:5173" }, open: (...args) => { actions.push(["open", ...args]); return tab; } };
  assert.equal(openStorefrontPreview("/preview/businesses/saved-shop", host), true);
  assert.deepEqual(actions, [["open", "about:blank", "_blank"], ["navigate", "http://localhost:5173/preview/businesses/saved-shop"]]);
  assert.equal(tab.opener, null);
});

test("blocked popups keep authenticated navigation in the current tab", () => {
  let assigned;
  const host = { location: { origin: "http://localhost:5173", assign: (url) => { assigned = url; } }, open: () => null };
  assert.equal(openStorefrontPreview("/preview/businesses/saved-shop", host), true);
  assert.equal(assigned, "http://localhost:5173/preview/businesses/saved-shop");
});

test("preview opener rejects foreign destinations and URL credentials", () => {
  let opened = false;
  const host = { location: { origin: "http://localhost:5173" }, open: () => { opened = true; } };
  assert.equal(openStorefrontPreview("https://elsewhere.test/preview/businesses/saved-shop", host), false);
  assert.equal(openStorefrontPreview("/preview/businesses/saved-shop?token=secret", host), false);
  assert.equal(openStorefrontPreview("http://user:password@localhost:5173/preview/businesses/saved-shop", host), false);
  assert.equal(opened, false);
});
