# BizXusAI chat response audit

## Verdict

Fixing these issues should make the bot more accurate about prices and variants, more consistent across follow-up questions, and clearer about what the customer should do next. The largest immediate gains should come from preserving useful WhatsApp answers and using verified product data when quoting prices or availability. Live model quality and the size of the improvement still need to be measured with representative conversations.

This review covers the customer-facing prompts and reply paths at commit `2228977`. Isolated checks executed the existing Python functions with synthetic data. Findings marked **source traced** follow the code path without a live model call. The [workflow audit](README.md) covers order submission, payment, stock, and browser test results.

Part 1 addresses PROMPT-02, PROMPT-04, PROMPT-05, PROMPT-06, and PROMPT-08 in the working tree. The [regression tests](../../backend/tests/test_chat_response_quality.py) cover precise variant facts, clarification, history, language, and targeted catalog lookup.

Part 2 addresses PROMPT-01, PROMPT-03, and PROMPT-07. WhatsApp preserves delivery and payment policy answers and keeps the full reply. Guest website chat opens a review for the saved cart after the visitor asks to check out. Confirmation submits the same items and quantities, checks the live variants and prices, and can return the existing order when the same review is retried. Guests with older draft cards can ask to check out again from their saved cart. Live provider and database verification is still pending. [Backend tests](../../backend/tests/test_chat_reply_checkout.py) · [Browser checkout test](../../frontend/tests/customer-chat/chat.spec.mjs)

| Severity | Findings | Meaning |
| --- | --- | --- |
| Critical | 0 confirmed in this review | A defect that blocks the core chat service across channels or directly creates a serious, irreversible outcome. |
| High | 4 | Gives a materially wrong shopping answer, replaces a relevant reply, or makes the order state unclear. |
| Medium | 4 | Makes replies less complete, consistent, or useful in specific situations. |
| Low | 0 recorded | Minor presentation issues are outside the findings below. |

## High severity

### PROMPT-01 · WhatsApp replaces valid delivery answers with a cart message

- **Origin and evidence.** After the model replies, `ground_model_reply` searches its text for general phrases such as “delivery details” or “your order.” A match replaces the entire reply with a saved-cart summary. An isolated check turned “For delivery details, see the shipping policy” into “Your cart is empty.” [Reply filter](../../backend/app/services/whatsapp_ordering_service.py#L88) · [Call site](../../backend/app/ai/agents/orchestrator_agent.py#L915)
- **Impact.** A customer asking about delivery may receive instructions to add a product and have to ask the original question again.
- **Fix and acceptance check.** Preserve general delivery and policy answers. Keep cart changes, order confirmation, and payment claims in handlers that verify the saved state. A delivery-policy question with an empty cart should retain the policy answer, and a claimed cart update should require a verified mutation.

### PROMPT-02 · The model receives rounded prices and incomplete variant facts

- **Origin and evidence.** The catalog formatter rounds base prices to whole numbers and includes up to six variant names without their own prices or availability. The prompt also instructs the model to use PKR while catalog rows can use another currency. In an isolated check, a shirt priced at USD 19.99 became “USD 20.” The Blue Medium variant appeared by name, and its USD 24.95 price and zero stock were absent. [Catalog formatter](../../backend/app/ai/agents/tools.py#L893) · [Prompt builder](../../backend/app/ai/agents/tools.py#L1106)
- **Impact.** A recommendation or comparison routed to the model can quote a rounded price, use the wrong currency, or imply that an unavailable variant is in stock.
- **Fix and acceptance check.** Pass exact amounts and currencies, plus the relevant variants and their public availability. Ask which variant the customer means when it affects the answer. A test asking about Blue Medium should return USD 24.95 and indicate that it is unavailable. Preserve the existing rule that exact inventory counts stay private.

### PROMPT-03 · Checkout wording can contradict the real draft or cart state

- **Origin and evidence.** The system prompt tells channels outside the customer portal to ask the customer to confirm a draft if they want to order. I generated a WhatsApp prompt that gave this instruction and also said “No draft order prepared.” Guest website chat separately creates a checkout draft and a basket proposal, so both can appear in the same turn. The prompt issue was reproduced in isolation. The guest draft and basket overlap was traced in source. [Channel instruction](../../backend/app/ai/agents/tools.py#L1145) · [Guest draft generation](../../backend/app/ai/agents/orchestrator_agent.py#L694) · [Guest confirm action](../../frontend/src/features/public/PublicBusinessChatPage.jsx#L67)
- **Impact.** After “I want two burgers,” a customer can be asked to confirm without a saved draft. On the website, they can also see a basket question beside an order confirmation button.
- **Fix and acceptance check.** Generate the next step from saved checkout state. An empty basket should ask for an item or quantity. A proposed addition should ask for permission to add it. An order confirmation should appear only after a complete review exists.

### PROMPT-04 · Direct price and availability replies can pick the first match

- **Origin and evidence.** The customer reply generator sends supported price and availability intents directly to a formatter whenever matching items exist. It supplies `matched_items[0]`. This path bypasses the model prompt and can run when upstream matching leaves multiple candidates. **Source traced.** [Direct catalog reply](../../backend/app/ai/agents/tools.py#L1440) · [Price and availability formatter](../../backend/app/ai/agents/tools.py#L354)
- **Impact.** If “How much is the blue shirt?” matches both a classic and a premium shirt, the bot can quote the first result as if the customer had chosen it.
- **Fix and acceptance check.** Answer immediately for a uniquely resolved product and variant. Where several candidates remain plausible, show the choices or ask one short question. Test a catalog with two matching blue shirts and a later follow-up that selects one.

## Medium severity

### PROMPT-05 · The current customer message can reach the model twice

- **Origin and evidence.** Signed-in business chat, guest chat, and WhatsApp save the current turn before loading recent history. The prompt builder copies the latest six history entries, then appends the current input. An isolated prompt check produced two copies of “Do you have blue shirts?” [Prompt history](../../backend/app/ai/agents/tools.py#L1190) · [Signed-in turn](../../backend/app/services/ai_chat_service.py#L527) · [Guest turn](../../backend/app/services/ai_chat_service.py#L712) · [WhatsApp turn](../../backend/app/services/whatsapp_service.py#L435)
- **Impact.** Repeated input wastes context space and can make short follow-ups harder to interpret. For example, “What about medium?” depends on the earlier product reference.
- **Fix and acceptance check.** Include the current turn once when assembling the model payload. Keep legitimate repeated questions from separate turns, and verify that the model still receives the earlier product reference.

### PROMPT-06 · A fixed shop language can override the customer's language

- **Origin and evidence.** The prompt uses the detected language when the shop language is configured as mixed. A fixed shop language takes precedence. An isolated check passed Roman Urdu detection to an English-configured shop and produced the instruction “Reply in simple English.” [Language precedence](../../backend/app/ai/agents/tools.py#L1137) · [Language instructions](../../backend/app/services/localization_service.py#L79)
- **Impact.** A customer who writes “Blue wali ki price kya hai?” can receive an English answer even though the bot recognized Roman Urdu. Different reply branches can also use different language rules.
- **Fix and acceptance check.** Agree on the shop-language policy. If the shop language is a default, use the customer's explicit or clearly detected preference and retain it across short replies such as “haan.” If a shop deliberately forces a language, apply that consistently across reply paths.

### PROMPT-07 · WhatsApp cleanup can remove the end of a useful reply

- **Origin and evidence.** Ordinary WhatsApp replies are cut at six retained lines, individual lines are shortened, and a final length cap applies. A local check put “Pickup closes at 7 PM” on line seven and verified that the text was dropped. Saved checkout and other selected deterministic replies already use a preservation path. [Reply cleanup](../../backend/app/ai/agents/tools.py#L1496) · [Preservation selection](../../backend/app/ai/agents/orchestrator_agent.py#L920)
- **Impact.** The customer can receive a message that looks complete but leaves out a pickup time, an exception, or the next action.
- **Fix and acceptance check.** Put the direct answer and required next step first, and split longer replies at meaningful boundaries. A reply with several options and a pickup cutoff should preserve the cutoff and the selected options.

### PROMPT-08 · Guest and WhatsApp chat can miss items in larger catalogs

- **Origin and evidence.** The agent reads up to 150 sellable or bookable catalog rows initially. It performs a targeted search outside that window only when a signed-in shopping context is present. Website guest chat and WhatsApp use the shared agent without that context. **Source traced.** [Initial catalog read](../../backend/app/ai/agents/tools.py#L776) · [Targeted search](../../backend/app/ai/agents/orchestrator_agent.py#L580)
- **Impact.** A customer can ask for a real bag that appears on the public storefront and get an irrelevant or incomplete answer because the bot never receives that catalog row.
- **Fix and acceptance check.** Add a tenant-scoped targeted catalog search for guest and WhatsApp turns. Seed more than 150 eligible items and verify that all three channels can find a named item outside the initial window.

## How to tell whether the chat improved

Replay the same conversations before and after the fixes using a known catalog and the same provider configuration. Include direct price questions, ambiguous product names, follow-ups in English and Roman Urdu, delivery questions, and the transition from cart to checkout. One useful example starts with “Show me the blue and black shirts,” continues with “Wohi blue wali medium mein hai? Price kya hai?”, and finishes with “Add two.”

Check whether the bot identifies the right item and variant, gives the exact price and availability, asks for clarification when needed, keeps the customer's language consistent, and displays the correct next step. Track how often replies come from catalog logic, a model, or the rules-based fallback so you can identify which path still needs work. [Response routing](../../backend/app/ai/agents/tools.py#L1440) · [Saved response source](../../backend/app/services/ai_chat_service.py#L635)

The current backend tools can support these fixes. MCP becomes relevant if the bot later needs an external catalog, inventory system, or CRM that exposes an MCP server.
