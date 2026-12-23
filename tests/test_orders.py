from sqlalchemy import event

from checkoutdesignator.models import OrderItem, OrderPayment, OrderStatus, PaymentMethod, ProductCategory
from checkoutdesignator.schemas import CustomerCreate, InventoryCreate, OrderCreate, OrderItemCreate, OrderRead
from checkoutdesignator.services import customers, inventory, orders


def test_list_orders_batches_relationships(session):
    customer = customers.create_customer(session, CustomerCreate(name="Order Customer"))
    item = inventory.upsert_item(
        session,
        InventoryCreate(sku="ORDER-TEST", name="Order Item", category=ProductCategory.SINGLE),
    )
    for _ in range(3):
        order = orders.create_order(session, OrderCreate(customer_id=customer.id))
        session.add(OrderItem(order_id=order.id, inventory_item_id=item.id, quantity=1, unit_price_cents=100))
        session.add(OrderPayment(order_id=order.id, payment_method=PaymentMethod.CASH, amount_cents=100))
    session.flush()
    session.expire_all()

    statements = []

    def record_statement(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(session.get_bind(), "before_cursor_execute", record_statement)
    try:
        result = orders.list_orders(session)
        serialized = [OrderRead.model_validate(order) for order in result]
    finally:
        event.remove(session.get_bind(), "before_cursor_execute", record_statement)

    assert len(statements) == 3
    assert len(serialized) == 3
    assert all(len(order.items) == 1 and len(order.payments) == 1 for order in serialized)


def test_order_pickup_updates_inventory_layers(session):
    customer = customers.create_customer(session, CustomerCreate(name="Pickup Pro"))
    item = inventory.upsert_item(
        session,
        InventoryCreate(
            sku="SKU-123",
            name="Staple Rare",
            category=ProductCategory.SINGLE,
            physical_quantity=5,
        ),
    )
    assert customer.id is not None
    assert item.id is not None

    order = orders.create_order(session, OrderCreate(customer_id=customer.id))
    assert order.id is not None

    orders.add_order_item(
        session,
        order.id,
        OrderItemCreate(inventory_item_id=item.id, quantity=3, unit_price_cents=1500),
    )

    open_order = orders.submit_order(session, order.id)
    assert open_order.status == OrderStatus.OPEN

    refreshed_item = inventory.get_item_or_raise(session, item.id)
    assert refreshed_item.allocated_quantity == 3
    assert refreshed_item.physical_quantity == 5

    closed_order = orders.update_order_status(session, order.id, OrderStatus.PICKED_UP)
    assert closed_order.status == OrderStatus.PICKED_UP

    final_item = inventory.get_item_or_raise(session, item.id)
    assert final_item.physical_quantity == 2
    assert final_item.allocated_quantity == 0
