(() => {
    const get = (id) => document.getElementById(id);
    const orders = get('orders-list-panel'),
        panel = get('refunds-overview-panel');
    const orderTab = get('orders-list-tab'),
        refundTab = get('orders-refunds-tab');
    const form = get('refunds-overview-filters'),
        rows = get('refunds-overview-rows');
    const message = get('refunds-overview-message');
    let page = 0,
        hasMore = false,
        busy = false,
        version = 0,
        applied = null;
    const limit = 20;
    const labels = {
        pending: 'Awaiting review',
        approved: 'Approved',
        processing: 'Processing',
        requires_action: 'Action required',
        succeeded: 'Succeeded',
        failed: 'Failed',
        rejected: 'Rejected'
    };
    const money = (value) =>
        new Intl.NumberFormat('en-MY', { style: 'currency', currency: 'MYR' }).format(
            Number(value)
        );
    const date = (value) =>
        value
            ? new Intl.DateTimeFormat('en-MY', {
                  timeZone: 'Asia/Kuala_Lumpur',
                  day: '2-digit',
                  month: 'short',
                  year: 'numeric',
                  hour: '2-digit',
                  minute: '2-digit'
              }).format(new Date(value))
            : '—';

    async function request(query) {
        const token = sessionStorage.getItem('vetdental_staff_token');
        if (!token) {
            window.location.replace('/web/');
            throw new Error('Please log in again.');
        }
        const controller = new AbortController(),
            timeout = setTimeout(() => controller.abort(), 20000);
        try {
            const response = await fetch(`/clinic-orders/refunds?${query}`, {
                headers: { Accept: 'application/json', Authorization: `Bearer ${token}` },
                cache: 'no-store',
                credentials: 'omit',
                signal: controller.signal
            });
            if (response.status === 401) {
                window.location.replace('/web/');
                throw new Error('Please log in again.');
            }
            const body = await response.json();
            if (!response.ok) {
                const detail = Array.isArray(body.detail)
                    ? body.detail.map((item) => item.msg).join(' ')
                    : body.detail;
                throw new Error(
                    typeof detail === 'string' ? detail : 'Refunds could not be loaded.'
                );
            }
            return body;
        } catch (error) {
            if (error.name === 'AbortError' || error instanceof TypeError)
                throw new Error('Cannot reach the server. Use Refresh to try again.');
            throw error;
        } finally {
            clearTimeout(timeout);
        }
    }

    function controls() {
        get('refunds-overview-previous').disabled = busy || page === 0;
        get('refunds-overview-next').disabled = busy || !hasMore;
        get('refunds-overview-apply').disabled = busy;
        get('refunds-overview-refresh').disabled = busy;
    }
    function filters() {
        const result = {};
        for (const [id, key] of [
            ['refunds-overview-from', 'date_from'],
            ['refunds-overview-to', 'date_to'],
            ['refunds-overview-search', 'q'],
            ['refunds-overview-status', 'status']
        ]) {
            const value = get(id).value.trim();
            if (value) result[key] = value;
        }
        return result;
    }
    function cell(row, text, className) {
        const td = document.createElement('td');
        td.textContent = text;
        if (className) td.className = className;
        row.appendChild(td);
        return td;
    }

    async function load(targetPage = 0, selected = filters()) {
        if (!form.reportValidity()) return;
        if (selected.date_from > selected.date_to) {
            message.textContent = 'From date must be before or equal to To date.';
            return;
        }
        const current = ++version;
        busy = true;
        controls();
        rows.replaceChildren();
        message.textContent = 'Loading refund requests…';
        try {
            const data = await request(
                new URLSearchParams({ ...selected, offset: targetPage * limit, limit })
            );
            if (current !== version || panel.hidden) return;
            if (!Array.isArray(data.items) || !data.summary)
                throw new Error('Invalid refund overview response.');
            page = targetPage;
            hasMore = data.has_more === true;
            applied = { ...selected };
            get('refunds-overview-total').textContent = data.summary.total;
            get('refunds-overview-pending').textContent = data.summary.pending;
            get('refunds-overview-processing').textContent = data.summary.processing;
            get('refunds-overview-amount').textContent = money(data.summary.refunded_amount);
            for (const item of data.items) {
                const row = document.createElement('tr');
                const reference = cell(row, `Refund #${item.refund_id}`);
                const order = document.createElement('small');
                order.textContent = `Order #${item.order_id}`;
                reference.appendChild(order);
                cell(row, date(item.requested_at));
                cell(row, item.customer_name);
                const amount = cell(row, money(item.refund_amount));
                const method = document.createElement('small');
                method.textContent =
                    { cash: 'Cash', online_banking: 'Online payment', card: 'Card' }[
                        item.payment_method
                    ] || item.payment_method;
                amount.appendChild(method);
                const reason = cell(row, '', 'refunds-overview-reason');
                const text = document.createElement('div');
                text.textContent = item.reason || '—';
                text.title = item.reason || '';
                reason.appendChild(text);
                const status = cell(row, '');
                const badge = document.createElement('span');
                badge.className = `refund-overview-badge status-${item.status}`;
                badge.textContent = labels[item.status] || item.status;
                status.appendChild(badge);
                if (item.stock_review_pending) {
                    const note = document.createElement('small');
                    note.textContent = 'Stock review pending';
                    status.appendChild(note);
                }
                const actions = cell(row, '');
                const view = document.createElement('button');
                view.type = 'button';
                view.className = 'secondary compact-button';
                view.textContent = [
                    'pending',
                    'approved',
                    'processing',
                    'requires_action',
                    'failed'
                ].includes(item.status)
                    ? 'Manage refund'
                    : item.stock_review_pending
                      ? 'Review stock'
                      : 'View details';
                view.addEventListener('click', () =>
                    window.dispatchEvent(
                        new CustomEvent('clinic-refund-open', {
                            detail: { orderId: item.order_id, refundId: item.refund_id }
                        })
                    )
                );
                actions.appendChild(view);
                rows.appendChild(row);
            }
            if (!data.items.length) {
                const row = document.createElement('tr');
                cell(
                    row,
                    'No refund requests match these filters.',
                    'refunds-overview-empty'
                ).colSpan = 7;
                rows.appendChild(row);
            }
            const first = data.total ? targetPage * limit + 1 : 0,
                last = targetPage * limit + data.items.length;
            get('refunds-overview-page').textContent =
                `Page ${page + 1} · ${first}–${last} of ${data.total}`;
            message.textContent =
                'Filtered by request date (MYT). Refunded amount includes succeeded refunds only. Open a request to review or manage it.';
        } catch (error) {
            if (current !== version) return;
            hasMore = false;
            message.textContent = error.message;
            get('refunds-overview-page').textContent = '';
            for (const id of [
                'refunds-overview-total',
                'refunds-overview-pending',
                'refunds-overview-processing',
                'refunds-overview-amount'
            ])
                get(id).textContent = '—';
        } finally {
            if (current === version) {
                busy = false;
                controls();
            }
        }
    }

    function selectTab(showRefunds) {
        orders.hidden = showRefunds;
        panel.hidden = !showRefunds;
        orderTab.setAttribute('aria-selected', String(!showRefunds));
        refundTab.setAttribute('aria-selected', String(showRefunds));
        orderTab.tabIndex = showRefunds ? -1 : 0;
        refundTab.tabIndex = showRefunds ? 0 : -1;
        if (showRefunds) load(0, applied || filters());
        else {
            version++;
            busy = false;
            controls();
        }
    }
    orderTab.addEventListener('click', () => selectTab(false));
    refundTab.addEventListener('click', () => selectTab(true));
    for (const tab of [orderTab, refundTab])
        tab.addEventListener('keydown', (event) => {
            if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
            event.preventDefault();
            const show = event.key === 'End' || (event.key !== 'Home' && tab === orderTab);
            selectTab(show);
            (show ? refundTab : orderTab).focus();
        });
    form.addEventListener('submit', (event) => {
        event.preventDefault();
        if (!busy) load(0, filters());
    });
    get('refunds-overview-refresh').addEventListener('click', () => load(0, filters()));
    get('refunds-overview-previous').addEventListener('click', () => {
        if (!busy && page > 0) load(page - 1, applied);
    });
    get('refunds-overview-next').addEventListener('click', () => {
        if (!busy && hasMore) load(page + 1, applied);
    });
    get('order-dialog').addEventListener('close', () => {
        if (!panel.hidden) load(0, applied || filters());
    });
    const parts = new Intl.DateTimeFormat('en-US', {
        timeZone: 'Asia/Kuala_Lumpur',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit'
    }).formatToParts(new Date());
    const part = (type) => parts.find((item) => item.type === type).value;
    const today = `${part('year')}-${part('month')}-${part('day')}`,
        start = new Date(`${today}T12:00:00Z`);
    start.setUTCDate(start.getUTCDate() - 29);
    get('refunds-overview-from').value = start.toISOString().slice(0, 10);
    get('refunds-overview-to').value = today;
})();
