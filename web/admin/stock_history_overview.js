(() => {
    const get = (id) => document.getElementById(id);
    const catalogueTab = get('product-catalogue-tab');
    const historyTab = get('product-history-tab');
    const catalogue = get('product-catalogue-panel');
    const history = get('stock-overview-panel');
    const form = get('stock-overview-filters');
    const rows = get('stock-overview-rows');
    const message = get('stock-overview-message');
    const previous = get('stock-overview-previous');
    const next = get('stock-overview-next');
    const limit = 20;
    let page = 0;
    let hasMore = false;
    let busy = false;
    let requestVersion = 0;
    let appliedFilters = null;

    const typeName = (value) =>
        ({
            adjustment: 'Stock adjustment',
            order_reserved: 'Order reservation',
            order_released: 'Order release',
            refund_return: 'Refund return'
        })[value] || String(value || 'Unknown').replaceAll('_', ' ');
    const signed = (value) => (value > 0 ? `+${value}` : String(value));
    const time = (value) =>
        new Intl.DateTimeFormat('en-MY', {
            timeZone: 'Asia/Kuala_Lumpur',
            day: '2-digit',
            month: 'short',
            year: 'numeric',
            hour: '2-digit',
            minute: '2-digit'
        }).format(new Date(value));

    async function request(path) {
        const token = sessionStorage.getItem('vetdental_staff_token');
        if (!token) {
            window.location.replace('/web/');
            throw new Error('Please log in again.');
        }
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 20000);
        try {
            const response = await fetch(path, {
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
                    typeof detail === 'string' ? detail : 'Stock history could not be loaded.'
                );
            }
            return body;
        } catch (error) {
            if (error.name === 'AbortError' || error instanceof TypeError) {
                throw new Error('Cannot reach the server. Use Refresh to try again.');
            }
            throw error;
        } finally {
            clearTimeout(timeout);
        }
    }

    function controls() {
        previous.disabled = busy || page === 0;
        next.disabled = busy || !hasMore;
        get('stock-overview-apply').disabled = busy;
        get('stock-overview-refresh').disabled = busy;
    }

    function filters() {
        const result = {};
        for (const [id, key] of [
            ['stock-overview-from', 'date_from'],
            ['stock-overview-to', 'date_to'],
            ['stock-overview-search', 'q'],
            ['stock-overview-product', 'product_id'],
            ['stock-overview-type', 'movement_type'],
            ['stock-overview-actor', 'actor']
        ]) {
            const value = get(id).value.trim();
            if (value) result[key] = value;
        }
        return result;
    }

    function optionList(id, entries, first) {
        const select = get(id);
        const selected = select.value;
        select.replaceChildren(new Option(first, ''));
        for (const entry of entries) select.add(new Option(entry.name, String(entry.id)));
        select.value = [...select.options].some((option) => option.value === selected)
            ? selected
            : '';
    }

    async function loadOptions() {
        const options = await request('/clinic-products/stock-history/options');
        if (
            !Array.isArray(options.products) ||
            !Array.isArray(options.actors) ||
            !Array.isArray(options.movement_types)
        ) {
            throw new Error('Invalid stock history filter options.');
        }
        optionList('stock-overview-product', options.products, 'All products');
        optionList(
            'stock-overview-actor',
            [{ id: 'system', name: 'System' }, ...options.actors],
            'All staff / system'
        );
        optionList(
            'stock-overview-type',
            options.movement_types.map((value) => ({ id: value, name: typeName(value) })),
            'All movements'
        );
    }

    function cell(row, text, className) {
        const element = document.createElement('td');
        element.textContent = text;
        if (className) element.className = className;
        row.appendChild(element);
        return element;
    }

    async function loadOverview(targetPage = 0, selectedFilters = filters()) {
        if (!form.reportValidity()) return;
        if (selectedFilters.date_from > selectedFilters.date_to) {
            message.textContent = 'From date must be before or equal to To date.';
            return;
        }
        const version = ++requestVersion;
        busy = true;
        controls();
        message.textContent = 'Loading stock movements…';
        rows.replaceChildren();
        try {
            const query = new URLSearchParams({
                ...selectedFilters,
                offset: targetPage * limit,
                limit
            });
            const result = await request(`/clinic-products/stock-history?${query}`);
            if (version !== requestVersion || history.hidden) return;
            if (!Array.isArray(result.items) || !result.summary)
                throw new Error('Invalid stock history response.');
            appliedFilters = { ...selectedFilters };
            page = targetPage;
            hasMore = result.has_more === true;
            for (const [id, key] of [
                ['stock-overview-count', 'movements'],
                ['stock-overview-added', 'units_added'],
                ['stock-overview-removed', 'units_removed'],
                ['stock-overview-net', 'net_change']
            ]) {
                get(id).textContent =
                    key === 'net_change' ? signed(result.summary[key]) : result.summary[key];
            }
            for (const item of result.items) {
                const row = document.createElement('tr');
                cell(row, time(item.created_at));
                const product = cell(row, item.product_name);
                const category = document.createElement('small');
                category.textContent = item.category_name;
                product.appendChild(category);
                cell(row, typeName(item.movement_type));
                cell(
                    row,
                    signed(item.quantity_change),
                    item.quantity_change > 0 ? 'stock-change-positive' : 'stock-change-negative'
                );
                cell(row, `${item.quantity_before} → ${item.quantity_after}`);
                cell(row, item.reason || '—', 'stock-overview-reason');
                cell(row, item.actor_name);
                cell(row, item.reference_order_id ? `#${item.reference_order_id}` : '—');
                rows.appendChild(row);
            }
            if (!result.items.length) {
                const row = document.createElement('tr');
                cell(
                    row,
                    'No stock movements match these filters.',
                    'stock-overview-empty'
                ).colSpan = 8;
                rows.appendChild(row);
            }
            const first = result.total ? targetPage * limit + 1 : 0;
            const last = targetPage * limit + result.items.length;
            get('stock-overview-page').textContent =
                `Page ${page + 1} · ${first}–${last} of ${result.total}`;
            message.textContent =
                'Read-only history. Totals describe the filtered movements, not current stock. Times are MYT.';
        } catch (error) {
            if (version !== requestVersion) return;
            hasMore = false;
            message.textContent = error.message;
            get('stock-overview-page').textContent = '';
            for (const id of [
                'stock-overview-count',
                'stock-overview-added',
                'stock-overview-removed',
                'stock-overview-net'
            ])
                get(id).textContent = '—';
        } finally {
            if (version === requestVersion) {
                busy = false;
                controls();
            }
        }
    }

    async function refresh() {
        busy = true;
        controls();
        message.textContent = 'Loading filters…';
        try {
            await loadOptions();
        } catch (error) {
            message.textContent = error.message;
            busy = false;
            controls();
            return;
        }
        if (history.hidden) {
            busy = false;
            controls();
            return;
        }
        await loadOverview(0, filters());
        busy = false;
        controls();
    }

    function selectTab(showHistory) {
        catalogue.hidden = showHistory;
        history.hidden = !showHistory;
        catalogueTab.setAttribute('aria-selected', String(!showHistory));
        historyTab.setAttribute('aria-selected', String(showHistory));
        catalogueTab.tabIndex = showHistory ? -1 : 0;
        historyTab.tabIndex = showHistory ? 0 : -1;
        if (showHistory) refresh();
        else {
            requestVersion++;
            busy = false;
            controls();
        }
    }
    catalogueTab.addEventListener('click', () => selectTab(false));
    historyTab.addEventListener('click', () => selectTab(true));
    for (const tab of [catalogueTab, historyTab])
        tab.addEventListener('keydown', (event) => {
            if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
            event.preventDefault();
            const show = event.key === 'End' || (event.key !== 'Home' && tab === catalogueTab);
            selectTab(show);
            (show ? historyTab : catalogueTab).focus();
        });
    form.addEventListener('submit', (event) => {
        event.preventDefault();
        if (!busy) loadOverview(0, filters());
    });
    get('stock-overview-refresh').addEventListener('click', refresh);
    previous.addEventListener('click', () => {
        if (!busy && page > 0) loadOverview(page - 1, appliedFilters);
    });
    next.addEventListener('click', () => {
        if (!busy && hasMore) loadOverview(page + 1, appliedFilters);
    });

    const parts = new Intl.DateTimeFormat('en-US', {
        timeZone: 'Asia/Kuala_Lumpur',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit'
    }).formatToParts(new Date());
    const part = (type) => parts.find((item) => item.type === type).value;
    const today = `${part('year')}-${part('month')}-${part('day')}`;
    const start = new Date(`${today}T12:00:00Z`);
    start.setUTCDate(start.getUTCDate() - 29);
    get('stock-overview-from').value = start.toISOString().slice(0, 10);
    get('stock-overview-to').value = today;
})();
