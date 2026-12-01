import test from 'node:test';
import assert from 'node:assert/strict';
import { canShowPurchase, chatSuggestions, displayPrice, productPath, safeImageSource } from '../src/components/chat/shoppingPresentation.js';

test('backend suggestions preserve explicit empty list and remove duplicates', () => {
  assert.deepEqual(chatSuggestions({ suggestions: [] }, ['fallback']), []);
  assert.deepEqual(chatSuggestions({ suggestions: ['A', ' A ', '', 42, 'B'] }), ['A', 'B']);
  assert.deepEqual(chatSuggestions(null, ['fallback']), ['fallback']);
});
test('purchase only for supported and available sellable listings', () => {
  const p = { canAddToCart: true, isSellable: true, availability: 'in_stock' };
  assert.equal(canShowPurchase(p), true);
  assert.equal(canShowPurchase({ ...p, availability: 'out_of_stock' }), false);
  assert.equal(canShowPurchase({ ...p, isSellable: false }), false);
  assert.equal(canShowPurchase({ ...p, canAddToCart: false }), false);
});
test('price formatting preserves currency, zero, missing and variant starting price', () => {
  assert.equal(displayPrice({ price: 0, currency: 'USD' }), 'USD 0');
  assert.equal(displayPrice({ price: null }), 'Price not listed');
  assert.equal(displayPrice({ price: 9, currency: 'PKR', priceFrom: true }), 'From PKR 9');
});
test('result routes encode IDs and images reject unsafe schemes', () => {
  assert.equal(productPath({ id: 'a/b', business: { slug: 'x/y' } }), '/customer/businesses/x%2Fy/items/a%2Fb');
  assert.equal(safeImageSource('https://example.com/a.png'), 'https://example.com/a.png');
  assert.equal(safeImageSource('/uploads/items/a.png'), '/uploads/items/a.png');
  assert.equal(safeImageSource('javascript:alert(1)'), '');
  assert.equal(safeImageSource('//evil.example/a'), '');
});
