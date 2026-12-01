import test from "node:test";
import assert from "node:assert/strict";
import { needsChatStripe, stripeHostedUrl, rememberGuestChatPayment, getGuestChatPayment, forgetGuestChatPayment, eligibleChatPaymentMethods, resolveFulfillmentRules, resolveSelectedFulfillmentType } from "../src/utils/chatPayment.js";

const order = {id:"order-1", transactionNumber:"ORD-1", transactionType:"order", status:"pending", paymentStatus:"unpaid", paymentPreference:{method:"stripe_test"},paymentAccessToken:"signed-token"};
test("only confirmed payable Stripe orders enter hosted checkout", () => {
  assert.equal(needsChatStripe(order), true);
  for (const change of [{paymentPreference:{method:"cod"}},{paymentStatus:"paid"},{status:"cancelled"},{transactionType:"inquiry"}]) assert.equal(needsChatStripe({...order,...change}),false);
});
test("hosted checkout target is restricted", () => {
  assert.equal(stripeHostedUrl("https://checkout.stripe.com/c/pay/test"),"https://checkout.stripe.com/c/pay/test");
  for (const url of ["http://checkout.stripe.com/","https://checkout.stripe.com.evil.test/","https://evil@checkout.stripe.com/","javascript:alert(1)","https://checkout.stripe.com:123/"]) assert.throws(()=>stripeHostedUrl(url));
});
test("guest retry stores only order capability, is tenant scoped and clears exact order", () => {
  const map=new Map(); const storage={setItem:(k,v)=>map.set(k,v),getItem:k=>map.get(k),removeItem:k=>map.delete(k)};
  const saved=rememberGuestChatPayment("shop",{...order,customerSnapshot:{email:"private"}},storage);
  assert.deepEqual(saved,{id:"order-1",token:"signed-token",number:"ORD-1",type:"order"});
  assert.deepEqual(getGuestChatPayment("shop",storage),saved);
  assert.equal(getGuestChatPayment("other",storage),null);
  forgetGuestChatPayment("shop","another-order",storage);
  assert.deepEqual(getGuestChatPayment("shop",storage),saved);
  forgetGuestChatPayment("shop","order-1",storage);
  assert.equal(getGuestChatPayment("shop",storage),null);
});
test("chat payment methods honor configured currency, minimum amount and enabled methods",()=>{
  const options={methods:[{code:"cod"},{code:"stripe_test",currency:"PKR",minimumAmount:200},{code:"wallet"}]};
  assert.deepEqual(eligibleChatPaymentMethods(options,[{currency:"USD"}]).map(m=>m.code),["cod"]);
  assert.deepEqual(eligibleChatPaymentMethods(options,[{currency:"PKR"}]).map(m=>m.code),["cod","stripe_test"]);
  assert.deepEqual(eligibleChatPaymentMethods(options,[{currency:"PKR",unitPrice:100,quantity:1}]).map(m=>m.code),["cod"]);
  assert.deepEqual(eligibleChatPaymentMethods(options,[{currency:"PKR",unitPrice:250,quantity:1}]).map(m=>m.code),["cod","stripe_test"]);
  assert.deepEqual(eligibleChatPaymentMethods(options,[{currency:"PKR"},{currency:"USD"}]).map(m=>m.code),["cod"]);
});
test("fulfillment resolver only allows configured modes and picks valid defaults",()=>{
  const deliveryOnly={fulfillmentRules:{allowedTypes:["delivery"],defaultType:"delivery"}};
  const pickupOnly={fulfillmentRules:{allowedTypes:["pickup"],defaultType:"pickup"}};
  const noneOnly={fulfillmentRules:{allowedTypes:["none"],defaultType:"none"}};
  assert.deepEqual(resolveFulfillmentRules(deliveryOnly),{allowedTypes:["delivery"],defaultType:"delivery"});
  assert.equal(resolveSelectedFulfillmentType("pickup",deliveryOnly,{}),"delivery");
  assert.equal(resolveSelectedFulfillmentType("",pickupOnly,{fulfillmentPreference:{type:"delivery"}}),"pickup");
  assert.equal(resolveSelectedFulfillmentType("delivery",noneOnly,{}),"none");
});
