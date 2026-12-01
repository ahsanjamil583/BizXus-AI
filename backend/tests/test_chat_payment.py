"""Phase 7 payment authorization and explicit stock-release contract (no live provider)."""
from contextlib import asynccontextmanager
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, MagicMock, patch

from bson import ObjectId
from fastapi import HTTPException

from app.services import payment_service
from app.services import stripe_checkout_service as stripe


class PaymentPreflightTests(TestCase):
    def test_cod_does_not_need_stripe(self):
        with patch.object(stripe.settings, 'stripe_secret_key', ''):
            stripe.validate_chat_payment('cod', 'order', [{'currency': 'PKR'}], 100)
            with self.assertRaises(HTTPException) as error:
                stripe.validate_chat_payment('stripe_test', 'order', [{'currency': 'PKR'}], 100)
            self.assertEqual(error.exception.status_code, 503)

    def test_currency_amount_and_type_must_be_payable(self):
        with patch.object(stripe.settings, 'stripe_secret_key', 'sk_test_unit'), patch.object(stripe.settings, 'stripe_currency', 'pkr'):
            stripe.validate_chat_payment('stripe_test', 'order', [{'currency': 'PKR'}], 100)
            for typ, currency, amount in [('order', 'USD', 100), ('inquiry', 'PKR', 100), ('quote_request', 'PKR', 100), ('order', 'PKR', .001), ('order', 'PKR', 0)]:
                with self.subTest(typ=typ, currency=currency, amount=amount), self.assertRaises(HTTPException):
                    stripe.validate_chat_payment('stripe_test', typ, [{'currency': currency}], amount)

    def test_hosted_url_strict(self):
        self.assertEqual(stripe.hosted_checkout_url({'url': 'https://checkout.stripe.com/c/pay/session'}), 'https://checkout.stripe.com/c/pay/session')
        for value in ['http://checkout.stripe.com/x', 'https://checkout.stripe.com.example/x', 'https://example.com/x', 'https://evil@checkout.stripe.com/x', 'https://checkout.stripe.com:999/x']:
            with self.subTest(value=value), self.assertRaises(HTTPException):
                stripe.hosted_checkout_url({'url': value})


class GuestAuthorizationTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tenant = {'_id': ObjectId()}
        self.order = {'_id': ObjectId(), 'tenantId': self.tenant['_id'], 'source': 'website', 'customerUserId': None}
        self.db = MagicMock()
        self.db.tenants.find_one = AsyncMock(return_value=self.tenant)
        self.db.transactions.find_one = AsyncMock(return_value=self.order)
        self.db.payment_records.find_one = AsyncMock(return_value=None)
        self.enterContext(patch.object(stripe, 'get_database', return_value=self.db))

    async def test_real_guest_source_included_but_registered_orders_excluded(self):
        token = stripe.public_payment_token(self.order)
        found = await stripe.authorize(str(self.order['_id']), slug='shop', access_token=token)
        self.assertEqual(found, self.order)
        query = self.db.transactions.find_one.await_args.args[0]
        self.assertIn('website', query['source']['$in'])
        self.assertIsNone(query['customerUserId'])
        self.assertEqual(query['tenantId'], self.tenant['_id'])

    async def test_missing_wrong_and_cross_order_token_rejected(self):
        for token in ['', 'bad', stripe.public_payment_token({**self.order, '_id': ObjectId()})]:
            with self.subTest(token=bool(token)), self.assertRaises(HTTPException) as err:
                await stripe.authorize(str(self.order['_id']), slug='shop', access_token=token)
            self.assertEqual(err.exception.status_code, 403)

    async def test_signed_in_order_is_customer_scoped(self):
        user = {'_id': ObjectId()}
        await stripe.authorize(str(self.order['_id']), user=user)
        self.assertEqual(self.db.transactions.find_one.await_args.args[0]['customerUserId'], user['_id'])


class CancellationTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.order = {'_id': ObjectId(), 'tenantId': ObjectId(), 'chatCheckout': True, 'transactionType': 'order', 'status': 'pending', 'paymentStatus': 'unpaid', 'paymentPreference': {'method':'stripe_test'}, 'inventoryStatus':'reserved', 'paymentOperation': {'token':'lease'}}
        self.user = {'_id': ObjectId()}
        self.db = MagicMock()
        self.db.payment_records.find.return_value.to_list = AsyncMock(return_value=[])
        self.db.transactions.find_one_and_update = AsyncMock(return_value={**self.order, 'status':'cancelled','inventoryStatus':'released'})
        self.enterContext(patch.object(stripe, 'get_database', return_value=self.db))
        self.enterContext(patch.object(stripe, 'authorize', new=AsyncMock(return_value=self.order)))
        self.enterContext(patch.object(stripe, 'order_lease', side_effect=self.lease))
        self.summary = self.enterContext(patch.object(payment_service, '_calculate_payment_summary', new=AsyncMock(return_value={'paid':0,'pending':0,'refunded':0})))
        self.restore = self.enterContext(patch('app.services.inventory_service.restore_transaction_stock', new=AsyncMock()))
        self.retrieve = self.enterContext(patch.object(stripe, 'retrieve_session', new=AsyncMock()))
        self.expire = self.enterContext(patch.object(stripe, 'expire_open_session', new=AsyncMock()))
        self.apply = self.enterContext(patch.object(stripe, 'apply_session', new=AsyncMock()))
        self.enterContext(patch.object(stripe, 'validate_session'))

    @asynccontextmanager
    async def lease(self, *args, **kwargs):
        yield self.order

    async def cancel(self):
        return await stripe.cancel_unpaid_chat_order(str(self.order['_id']), user=self.user)

    def pending(self, **extra):
        self.db.payment_records.find.return_value.to_list.return_value = [{'status':'pending_verification', 'provider':'stripe','providerSessionId':'cs_test_example', **extra}]

    async def test_no_attempt_cancel_releases_once_and_updates_under_lease(self):
        result = await self.cancel()
        self.assertEqual(result['status'], 'cancelled')
        self.restore.assert_awaited_once_with(self.order, self.user['_id'])
        self.assertEqual(self.db.transactions.find_one_and_update.await_args.args[0]['paymentOperation.token'], 'lease')
        self.order['status'] = 'cancelled'
        await self.cancel()
        self.restore.assert_awaited_once()

    async def test_open_session_expired_and_synced_before_release(self):
        self.pending()
        self.retrieve.return_value = {'status':'open','payment_status':'unpaid'}
        self.expire.return_value = {'status':'expired','payment_status':'unpaid'}
        await self.cancel()
        self.expire.assert_awaited_once_with('cs_test_example')
        self.apply.assert_awaited_once()
        self.restore.assert_awaited_once()

    async def test_concurrent_payment_wins(self):
        self.pending()
        self.retrieve.return_value = {'status':'open','payment_status':'unpaid'}
        self.expire.return_value = {'status':'complete','payment_status':'paid'}
        with self.assertRaises(HTTPException) as err:
            await self.cancel()
        self.assertEqual(err.exception.status_code, 409)
        self.apply.assert_awaited_once()
        self.restore.assert_not_awaited()

    async def test_uncertain_attempt_blocks_release(self):
        self.pending(providerSessionId='')
        with self.assertRaises(HTTPException):
            await self.cancel()
        self.restore.assert_not_awaited()

    async def test_failed_but_processing_attempt_blocks_release(self):
        self.pending(status='failed')
        self.retrieve.return_value = {'status':'complete','payment_status':'unpaid'}
        with self.assertRaises(HTTPException):
            await self.cancel()
        self.restore.assert_not_awaited()

    async def test_paid_or_progressed_or_non_chat_order_cannot_cancel(self):
        original = dict(self.order)
        for change in [{'paymentStatus':'paid'}, {'status':'completed'}, {'chatCheckout':False}, {'paymentPreference':{'method':'cod'}}]:
            self.order.clear()
            self.order.update(original, **change)
            with self.subTest(change=change), self.assertRaises(HTTPException):
                await self.cancel()
        self.restore.assert_not_awaited()

    async def test_inventory_failure_does_not_mark_cancelled(self):
        self.restore.side_effect = HTTPException(409, 'Inventory needs reconciliation')
        with self.assertRaises(HTTPException):
            await self.cancel()
        self.db.transactions.find_one_and_update.assert_not_awaited()


class WebhookRecoveryTests(IsolatedAsyncioTestCase):
    async def test_signed_event_can_recover_session_before_local_id_write(self):
        order = {'_id': ObjectId(), 'tenantId': ObjectId()}
        record = {'_id': ObjectId(), 'providerSessionId': ''}
        session = {'id': 'cs_test_recovered'}
        db = MagicMock()
        db.payment_records.find_one = AsyncMock(return_value=record)
        @asynccontextmanager
        async def lease(*args): yield order
        with patch.object(stripe, 'get_database', return_value=db), patch.object(stripe, 'order_lease', side_effect=lease), patch.object(stripe, 'retrieve_session', new=AsyncMock(return_value=session)) as retrieve, patch.object(stripe, 'apply_session', new=AsyncMock(return_value={'providerStatus':'paid'})) as apply:
            result = await stripe.sync_order(order, session['id'], str(record['_id']), 'checkout.session.completed')
        self.assertEqual(result['providerStatus'], 'paid')
        self.assertEqual(db.payment_records.find_one.await_args.args[0]['_id'], record['_id'])
        self.assertIn({'providerSessionId':''}, db.payment_records.find_one.await_args.args[0]['$or'])
        retrieve.assert_awaited_once_with(session['id'])
        apply.assert_awaited_once_with(session, order, record, 'checkout.session.completed')
