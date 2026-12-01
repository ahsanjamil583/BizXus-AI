"""Read-only, customer-facing shopping presentation. No model-generated actions or facts."""
from bson import ObjectId

from app.db.mongodb import get_database
from app.services.customer_portal_common_service import MARKETPLACE_ITEM_QUERY, MARKETPLACE_TENANT_QUERY
from app.services.marketplace_ai_service import (
    attach_business_offerings,
    business_result,
    load_public_item_custom_keys,
    product_result,
)


def shopping_presentation(tenant=None, items=(), *, category='', focused=None, comparisons=(),
                          payment_options=None, fulfillment=(), cart_count=0, has_businesses=True):
    """Build prompts from verified capabilities, not owner prompt fragments or model output."""
    if tenant is None:
        prompts = []
        if items:
            prompts.append('What products or services do you sell?')
        if has_businesses:
            prompts.append('Show available businesses')
        if any(i.get('itemType') != 'service' for i in items):
            prompts += ['Browse available products', 'Find products within my budget', 'Compare products']
        if any(i.get('itemType') == 'service' for i in items):
            prompts.append('Show available services')
        return {'title': 'What are you looking for today?',
                'welcome': 'Discover public businesses and their available offerings. Ask in English or Roman Urdu.',
                'suggestions': prompts,
                'emptyBasketMessage': 'Find a public product and choose its business to continue shopping.' if items else 'Explore public businesses and their available offerings.'}
    name = str(tenant.get('name') or 'this business')[:160]
    category = category.lower()
    products = [i for i in items if i.get('itemType') != 'service']
    services = [i for i in items if i.get('itemType') == 'service']
    business = business_result(tenant)
    cards = [product_result(i, business, {}) for i in items]
    can_order = any(c and c.get('canAddToCart') for c in cards)
    prompts = []
    if focused:
        prompts += ['What is its price?', 'Is it available?', 'Tell me more about it']
        if any(v.get('isActive', True) for v in focused.get('variants') or []):
            prompts.append('What variants are available?')
        if (product_result(focused, business, {}) or {}).get('canAddToCart'):
            prompts.append('Add one of these to my cart')
    else:
        if items:
            prompts.append('What products or services do you sell?')
        if products:
            if any(word in category for word in ('restaurant', 'cafe', 'bakery', 'food')):
                prompts.append('Show me the menu')
            elif 'pharmacy' in category:
                prompts.append('Show available products')
            else:
                prompts.append('Show me your products')
            if products[0].get('name'):
                prompts.append(f'Is {str(products[0]["name"])[:160]} available?')
        if services:
            prompts.append('Show available services')
            if services[0].get('name'):
                prompts.append(f'Tell me about {str(services[0]["name"])[:160]}')
            if 'bookings' in tenant.get('enabledModuleCodes', []) and any(i.get('isBookable') for i in services):
                prompts.append('How can I request a booking?')
        if len(comparisons) >= 2:
            prompts.append('Compare these products')
        elif len(products) >= 2 and products[0].get('name') and products[1].get('name'):
            prompts.append(f'Compare {str(products[0]["name"])[:160]} and {str(products[1]["name"])[:160]}')
        option_keys = {str(k).lower() for item in products for v in (item.get('variants') or []) if v.get('isActive', True) for k in (v.get('optionValues') or {})}
        if 'size' in option_keys:
            prompts.append('What sizes are available?')
        if option_keys & {'color', 'colour'}:
            prompts.append('What colors are available?')
        if any('warranty' in str(i.get('description', '')).lower() for i in products):
            prompts.append('What warranty information is listed?')
        if products and products[0].get('name'):
            prompts.append(f'Tell me about {str(products[0]["name"])[:160]}')
        if can_order:
            # Guidance rather than an implicit order or arbitrary example product.
            prompts.append('How can I place an order?')
    if 'delivery' in fulfillment:
        prompts.append('What are the delivery options?')
    if 'pickup' in fulfillment:
        prompts.append('What are the pickup options?')
    if (payment_options or {}).get('methods') and can_order:
        prompts.append('What payment methods are available?')
    if cart_count:
        prompts.append('Show my cart')
    if (tenant.get('businessDetails') or {}).get('openingHours'):
        prompts.append('What are your opening hours?')
    prompts.append('Tell me about this business')
    offerings = 'products and services' if products and services else 'products' if products else 'services' if services else 'business information'
    welcome = f'Ask about {offerings}, prices and availability.' if items else 'Ask about this business and its public information.'
    if focused:
        welcome = f'You are discussing {str(focused.get("name") or "an item")[:160]}. Ask about it or explore other offerings from this business.'
    if can_order:
        welcome += ' I can help you review selections before ordering.'
    empty = (f'Choose an available item from {name} to review before ordering.' if can_order
             else f'Browse {name} or ask about its available offerings and contact information.')
    return {'title': f'Welcome to {name}', 'welcome': welcome, 'suggestions': list(dict.fromkeys(prompts)),
            'emptyBasketMessage': empty}


async def get_shopping_presentation(context, tenant_view, basket):
    db = get_database()
    tenant = context.tenant
    if tenant is None:
        # Use separate existence queries so a large product catalog cannot hide services.
        tenants = [t['_id'] async for t in db.tenants.find(MARKETPLACE_TENANT_QUERY, {'_id': 1})]
        query = {**MARKETPLACE_ITEM_QUERY, 'tenantId': {'$in': tenants}}
        items = []
        if tenants:
            for item_type in ({'$ne': 'service'}, 'service'):
                row = await db.items.find_one({**query, 'itemType': item_type}, {'itemType': 1})
                if row:
                    items.append(row)
        return shopping_presentation(items=items, has_businesses=bool(tenants))
    category = await db.business_categories.find_one({'_id': tenant.get('businessCategoryId')}, {'name': 1}) if tenant.get('businessCategoryId') else None
    query = {**MARKETPLACE_ITEM_QUERY, 'tenantId': tenant['_id']}
    # Include each offering type, even if one fills the usual catalog window.
    items = await db.items.find(query).limit(60).to_list(length=60)
    for item_type in ('product', 'service'):
        row = await db.items.find_one({**query, 'itemType': item_type})
        if row and all(i['_id'] != row['_id'] for i in items):
            items.append(row)
    if context.focused_item and all(i['_id'] != context.focused_item['_id'] for i in items):
        items.append(context.focused_item)
    return shopping_presentation(tenant, items, category=(category or {}).get('name', ''),
        focused=context.focused_item, comparisons=context.comparison_item_ids,
        payment_options=tenant_view.get('paymentOptions'), fulfillment=(tenant_view.get('fulfillmentRules') or {}).get('allowedTypes') or [],
        cart_count=len((basket.get('basket') or {}).get('lines') or []))


async def business_chat_results(context, turn):
    """Re-query server-selected IDs under the active public tenant; never parse reply text."""
    info = turn.get('shoppingPresentation') or {}
    if not info.get('itemIds') and not info.get('showBusiness'):
        return None
    context.require('business_catalog')
    db = get_database()
    tenant = await db.tenants.find_one({**MARKETPLACE_TENANT_QUERY, '_id': context.tenant['_id']})
    if not tenant:
        return None
    category = await db.business_categories.find_one({'_id': tenant.get('businessCategoryId')}, {'name': 1}) if tenant.get('businessCategoryId') else None
    business = business_result(tenant, (category or {}).get('name', ''))
    ids = list(dict.fromkeys(i for i in info.get('itemIds', [])[:8] if ObjectId.is_valid(i)))
    items = {str(i['_id']): i async for i in db.items.find({**MARKETPLACE_ITEM_QUERY, 'tenantId': tenant['_id'], '_id': {'$in': [ObjectId(i) for i in ids]}})} if ids else {}
    cards = [product_result(items[i], business, {}) for i in ids if i in items]
    cards = [c for c in cards if c]
    return {'products': cards, 'businesses': await attach_business_offerings(db, [business]) if info.get('showBusiness') else [],
            'comparison': bool(info.get('comparison') and len(cards) >= 2)} if cards or info.get('showBusiness') else None


async def visible_result_snapshots(context, messages, key):
    """Recheck and refresh stored structured listings against live catalog/visibility without altering orders."""
    result_messages = [m for m in messages if m.get(key)]
    if not result_messages:
        return messages
    tenant_ids, item_ids = set(), set()
    for message in result_messages:
        result = message[key]
        for product in result.get('products') or []:
            if ObjectId.is_valid(product.get('id')):
                item_ids.add(ObjectId(product['id']))
            business = product.get('business') or {}
            if ObjectId.is_valid(business.get('id')):
                tenant_ids.add(ObjectId(business['id']))
        for business in result.get('businesses') or []:
            if ObjectId.is_valid(business.get('id')):
                tenant_ids.add(ObjectId(business['id']))
            for item in business.get('offerings') or []:
                if ObjectId.is_valid(item.get('id')):
                    item_ids.add(ObjectId(item['id']))
    if context.tenant:
        tenant_ids &= {context.tenant['_id']}
    db = get_database()
    tenant_projection = {
        'name': 1, 'slug': 1, 'description': 1, 'address.city': 1, 'enabledModuleCodes': 1,
        'businessCategoryId': 1, 'settings.currency': 1, 'businessDetails.openingHours': 1,
        'businessDetails.fulfillmentTypes': 1, 'logo': 1,
    }
    tenants = {str(t['_id']): t async for t in db.tenants.find(
        {**MARKETPLACE_TENANT_QUERY, '_id': {'$in': list(tenant_ids)}}, tenant_projection)} if tenant_ids else {}
    item_projection = {
        'tenantId': 1, 'name': 1, 'description': 1, 'itemType': 1, 'price': 1, 'currency': 1,
        'isSellable': 1, 'isBookable': 1, 'isStockTracked': 1, 'stock': 1, 'variants': 1,
        'serviceDetails': 1, 'images': 1, 'unit': 1, 'customFields': 1,
    }
    items = {str(i['_id']): i async for i in db.items.find(
        {**MARKETPLACE_ITEM_QUERY, '_id': {'$in': list(item_ids)}, 'tenantId': {'$in': [ObjectId(i) for i in tenants]}},
        item_projection,
    )} if item_ids and tenants else {}
    public_keys_by_tenant = await load_public_item_custom_keys(db, [ObjectId(i) for i in tenants]) if items and tenants else {}

    def visible_business(business):
        live = tenants.get(business.get('id'))
        if not live or live.get('slug') != business.get('slug'):
            return None
        refreshed = business_result(live, business.get('category', ''))
        return {
            **business,
            **refreshed,
            **({'offerings': [
                {**i, 'name': str((items[i.get('id')] or {}).get('name') or i.get('name') or '')[:160]}
                for i in business['offerings']
                if items.get(i.get('id')) and str(items[i.get('id')]['tenantId']) == business['id']
            ]} if 'offerings' in business else {}),
        }

    def refreshed_product(snapshot, business):
        live_item = items.get(snapshot.get('id'))
        if not live_item or str(live_item.get('tenantId')) != business['id']:
            return None
        if 'name' not in live_item:
            live_price = live_item.get('price', snapshot.get('price'))
            snap_price = snapshot.get('price')
            return {
                **snapshot,
                'price': live_price,
                'business': business,
                **({'snapshotPrice': snap_price, 'priceChanged': True} if snap_price != live_price else {}),
            }
        live_card = product_result(
            live_item,
            business,
            {},
            public_custom_keys=public_keys_by_tenant.get(live_item.get('tenantId'), set()),
        )
        if not live_card:
            return None
        snap_price = snapshot.get('price')
        snap_avail = snapshot.get('availability')
        if snap_price is not None and snap_price != live_card['price']:
            live_card['snapshotPrice'] = snap_price
            live_card['priceChanged'] = True
        if snap_avail and snap_avail != live_card['availability']:
            live_card['availabilityChanged'] = True
        return live_card

    output = []
    for message in messages:
        if not message.get(key):
            output.append(message)
            continue
        result = message[key]
        products, businesses = [], []
        for product in result.get('products') or []:
            business = visible_business(product.get('business') or {})
            if business:
                fresh = refreshed_product(product, business)
                if fresh:
                    products.append(fresh)
        for business in result.get('businesses') or []:
            visible = visible_business(business)
            if visible:
                businesses.append(visible)
        output.append({**message, key: {**result, 'products': products, 'businesses': businesses,
                                       **({'comparison': bool(result['comparison'] and len(products) >= 2)} if 'comparison' in result else {})}})
    return output
