<script setup>
// Dialog content of the "invoice_info" message action (data = parsed invoice_info.json).
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps({
    data: {
        type: Object,
        required: true,
    },
});

const { t, locale } = useI18n();

const invoice = computed(() => props.data.invoice_data ?? {});
const organizer = computed(() => props.data.organizer_data ?? {});
const items = computed(() => Array.isArray(invoice.value.items) ? invoice.value.items : []);

// date and time are pre-formatted strings, e.g. "Do. 26.11.2026" and "23:00"
const when = computed(() => [props.data.date, props.data.time].filter(Boolean).join(', '));
const person = computed(() => [organizer.value.first_name, organizer.value.last_name].filter(Boolean).join(' '));

const toNumber = (value) => {
    if (typeof value === 'number') return value;
    const number = Number(value);
    return value !== '' && value != null && Number.isFinite(number) ? number : null;
};

// Austrian format for German ("€ 1.234,50")
const moneyFormat = computed(() => new Intl.NumberFormat(locale.value === 'de' ? 'de-AT' : locale.value,
    { style: 'currency', currency: 'EUR' }));
const formatMoney = (value) => {
    const number = toNumber(value);
    return number === null ? (value ?? '') : moneyFormat.value.format(number);
};
</script>

<template>
    <div class="invoice-info">
        <section v-if="when || data.event" class="event">
            <p v-if="when" class="event-when">{{ when }}</p>
            <p v-if="data.event" class="event-name">{{ data.event }}</p>
        </section>

        <section v-if="organizer.name || person" class="organizer">
            <p class="section-label">{{ t('message.invoice_organizer') }}</p>
            <p v-if="organizer.name" class="organizer-name">{{ organizer.name }}</p>
            <p v-if="person">{{ person }}</p>
        </section>

        <table class="items">
            <thead>
                <tr>
                    <th>{{ t('message.invoice_item') }}</th>
                    <th class="amount">{{ t('message.invoice_gross') }}</th>
                </tr>
            </thead>
            <tbody>
                <tr v-for="(item, index) in items" :key="index">
                    <td>{{ item.item }}</td>
                    <!-- an item has either a gross price or a text (e.g. billed by hours) -->
                    <td v-if="item.text" class="amount item-text">{{ item.text }}</td>
                    <td v-else class="amount">{{ formatMoney(item.brutto) }}</td>
                </tr>
                <tr v-if="!items.length">
                    <td colspan="2" class="no-items">{{ t('message.invoice_no_items') }}</td>
                </tr>
            </tbody>
        </table>
    </div>
</template>

<style lang="scss" scoped>
.invoice-info {
    min-width: min(32rem, 80vw);
    // long invoices scroll inside the dialog, so its title and OK button stay on screen
    max-height: calc(100vh - 16rem);
    overflow-y: auto;
    touch-action: pan-y;
    overscroll-behavior: contain;
    font-size: 1.25rem;
    line-height: 1.4;

    p {
        margin: 0;
    }
}

section {
    margin-bottom: 1.5rem;
}

.event-when {
    color: color.scale($light-text, $lightness: 30%);
}

.event-name {
    font-size: 1.6rem;
    font-weight: bold;
}

.section-label {
    font-size: 0.9rem;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: color.scale($light-text, $lightness: 40%);
}

.organizer-name {
    font-weight: bold;
}

.items {
    width: 100%;
    border-collapse: collapse;

    th,
    td {
        padding: 0.5rem 0.75rem;
        text-align: left;
        overflow-wrap: anywhere;
    }

    thead th {
        font-size: 0.9rem;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        color: color.scale($light-text, $lightness: 40%);
        border-bottom: 2px solid $light-border;
    }

    tbody tr {
        border-bottom: 1px solid color.scale($light-border, $lightness: 80%);

        &:nth-child(even) {
            background-color: color.scale($light-highlight, $alpha: -50%);
        }
    }

    // text instead of a price: may be longer than an amount, so allow wrapping
    .amount.item-text {
        white-space: normal;
        font-style: italic;
    }

    .amount {
        text-align: right;
        white-space: nowrap;
        font-variant-numeric: tabular-nums;
    }

    .no-items {
        font-style: italic;
        color: color.scale($light-text, $lightness: 40%);
    }
}
</style>
