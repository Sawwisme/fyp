import unittest
from datetime import date,datetime,timedelta
from decimal import Decimal
from sqlalchemy import create_engine,select,func
from sqlalchemy.orm import Session
from fastapi import HTTPException
from app.models import User,Clinic,ClinicAdministrator,Order,Payment,Transaction,Refund
from app.services import clinic_refund_service as service


class RefundOverviewTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        for model in [User,Clinic,ClinicAdministrator,Order,Payment,Transaction,Refund]:
            model.__table__.create(self.engine)
        self.db=Session(self.engine)
        self.admin=User(user_id=1,full_name='Admin',email='a@example.com',password_hash='unused',role='clinic_administrator',status='active')
        self.db.add_all([self.admin,User(user_id=2,full_name='Owner',email='b@example.com',password_hash='unused',role='pet_owner',status='active'),
            User(user_id=3,full_name='Other Owner',email='c@example.com',password_hash='unused',role='pet_owner',status='active'),
            Clinic(clinic_id=1,clinic_code='C1',clinic_name='Clinic One',status='active'),
            Clinic(clinic_id=2,clinic_code='C2',clinic_name='Clinic Two',status='active')])
        self.db.flush();self.db.add(ClinicAdministrator(user_id=1,clinic_id=1,clinic_name='Clinic One',membership_status='approved'))
        entries=[(1,101,1,'pending',10,datetime(2026,12,4,16),True),
                 (2,102,1,'succeeded',20,datetime(2026,12,5,15,59),True),
                 (3,103,1,'rejected',30,datetime(2026,12,4,15,59),True),
                 (4,104,1,'approved',40,datetime(2026,12,5,16),True),
                 (5,105,2,'pending',50,datetime(2026,12,5,12),True),
                 (6,106,1,'requires_action',60,datetime(2026,12,5,12),True),
                 (7,107,1,'pending',70,datetime(2026,12,5,12),False)]
        for rid,oid,cid,status,amount,requested,managed in entries:
            owner=3 if cid==2 else 2
            self.db.add(Order(order_id=oid,clinic_id=cid,pet_owner_id=1,recipient_name='Recipient',shipping_address='Clinic address',shipping_method='pickup',
                subtotal=amount,shipping_fee=0,total_amount=amount,order_status='refunded' if status=='succeeded' else 'completed',
                checkout_key=f'00000000-0000-0000-0000-{oid:012d}' if managed else None))
            self.db.flush()
            self.db.add(Payment(payment_id=rid,order_id=oid,payment_method='online_banking',payment_status='refunded' if status=='succeeded' else 'paid',amount=amount))
            self.db.flush()
            self.db.add(Transaction(transaction_id=rid,user_id=owner,order_id=oid,payment_id=rid,transaction_type='payment',transaction_status='completed',amount=amount))
            self.db.flush()
            self.db.add(Refund(refund_id=rid,transaction_id=rid,requested_by=owner,refund_amount=amount,status=status,requested_at=requested,
                reason='Refund % example' if rid==1 else 'Order refund requested'))
        # A non-shop refund must not leak into the shop refund overview.
        self.db.add(Transaction(transaction_id=8,user_id=2,order_id=None,payment_id=None,transaction_type='payment',transaction_status='completed',amount=80))
        self.db.flush()
        self.db.add(Refund(refund_id=8,transaction_id=8,requested_by=2,refund_amount=80,status='pending',requested_at=datetime(2026,12,5,12)))
        self.db.commit()

    def tearDown(self):self.db.close();self.engine.dispose()

    def overview(self,**kwargs):
        return service.list_clinic_refund_overview(self.db,self.admin,date(2026,12,5),date(2026,12,5),**kwargs)

    def test_clinic_scope_requested_date_and_managed_order_scope(self):
        result=self.overview()
        self.assertEqual([r['refund_id'] for r in result['items']],[2,6,1])
        self.assertEqual(result['total'],3)

    def test_filtered_summary_counts_succeeded_money_only(self):
        result=self.overview(limit=1)
        self.assertEqual(result['summary']['total'],3)
        self.assertEqual(result['summary']['pending'],1)
        self.assertEqual(result['summary']['processing'],1)
        self.assertEqual(Decimal(result['summary']['refunded_amount']),Decimal('20'))
        self.assertTrue(result['has_more'])

    def test_pagination(self):
        first=self.overview(limit=1)
        second=self.overview(offset=1,limit=1)
        self.assertEqual(first['items'][0]['refund_id'],2)
        self.assertEqual(second['items'][0]['refund_id'],6)

    def test_status_filter(self):
        result=self.overview(status='pending')
        self.assertEqual(result['total'],1)
        self.assertEqual(result['items'][0]['refund_id'],1)

    def test_invalid_status_rejected(self):
        with self.assertRaises(HTTPException):self.overview(status='unknown')

    def test_search_order_refund_and_literal_wildcard(self):
        self.assertEqual(self.overview(q='#102')['items'][0]['refund_id'],2)
        self.assertEqual(self.overview(q='#6')['items'][0]['refund_id'],6)
        self.assertEqual(self.overview(q='%')['total'],1)
        self.assertEqual(self.overview(q='Other Owner')['total'],0)

    def test_customer_and_stock_review_details(self):
        item=self.overview(status='succeeded')['items'][0]
        self.assertEqual(item['customer_name'],'Owner')
        self.assertTrue(item['stock_review_pending'])
        self.assertEqual(item['requested_at'].utcoffset(),timedelta(0))

    def test_invalid_period_rejected(self):
        with self.assertRaises(HTTPException):
            service.list_clinic_refund_overview(self.db,self.admin,date(2026,12,6),date(2026,12,5))

    def test_non_admin_denied(self):
        self.admin.role='veterinarian'
        with self.assertRaises(HTTPException) as result:self.overview()
        self.assertEqual(result.exception.status_code,403)

    def test_read_does_not_process_or_change_refunds(self):
        self.overview()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(Refund)),8)
        self.assertEqual(self.db.get(Refund,1).status,'pending')
        self.assertEqual(self.db.get(Payment,1).payment_status,'paid')


if __name__=='__main__':unittest.main()
