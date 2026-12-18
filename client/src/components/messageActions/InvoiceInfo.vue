<script setup>
// Dialog content of the "invoice_info" message action (data = parsed invoice_info.json).
import { computed, inject } from 'vue'
import { useI18n } from 'vue-i18n'

import AddressTransfer from './AddressTransfer.vue';
import PrintButton from '@/components/PrintButton.vue';

const props = defineProps({
    data: {
        type: Object,
        required: true,
    },
    // message file path; needed to print and to transfer the invoice address to Wiffzack
    messagePath: {
        type: String,
        default: null,
    },
    // persisted state of this action
    state: {
        type: Object,
        default: () => ({}),
    },
    onChanged: {
        type: Function,
        default: null,
    },
});

const { t, locale } = useI18n();
// button row of the surrounding (fullscreen) ModalDialog, if any: the print button goes there
const footer = inject('modalFooter', null);

const invoice = computed(() => props.data.invoice_data ?? {});
const organizer = computed(() => props.data.organizer_data ?? {});
const invoiceAddress = computed(() => {
    const address = invoice.value.address;
    return address && typeof address === 'object' && !Array.isArray(address) ? address : null;
});
const items = computed(() => Array.isArray(invoice.value.items) ? invoice.value.items : []);

// date and time are pre-formatted strings, e.g. "Do. 26.11.2026" and "23:00"
const when = computed(() => [props.data.date, props.data.time].filter(Boolean).join(', '));
// the invoice address replaces the organizer (and the organizer's address) for display, if present
const party = computed(() => {
    const source = invoiceAddress.value ?? organizer.value;
    const organizerAddress = organizer.value.address;
    const address = invoiceAddress.value
        ?? (organizerAddress && typeof organizerAddress === 'object' && !Array.isArray(organizerAddress) ? organizerAddress : {});
    return {
        label: invoiceAddress.value ? t('message.invoice_address') : t('message.invoice_organizer'),
        name: source.name,
        person: [source.first_name, source.last_name].filter(Boolean).join(' '),
        street: address.street,
        place: [address.zip, address.city].filter(Boolean).join(' '),
    };
});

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
        <!-- in the dialog's button row if possible, otherwise on top, so it is reachable without
             scrolling a long invoice -->
        <Teleport v-if="messagePath" defer :to="footer" :disabled="!footer">
            <PrintButton :class="{ 'print-inline': !footer }" document="invoice_info" :params="{ message_path: messagePath }" />
        </Teleport>

        <!-- event and address beside the items, to use the width of the 800x600 screen -->
        <div class="columns">
            <div class="details">
                <section v-if="when || data.event" class="event">
                    <p v-if="when" class="event-when">{{ when }}</p>
                    <p v-if="data.event" class="event-name">{{ data.event }}</p>
                </section>

                <section v-if="party.name || party.person || party.street || party.place" class="organizer">
                    <p class="section-label">{{ party.label }}</p>
                    <p v-if="party.name" class="organizer-name">{{ party.name }}</p>
                    <p v-if="party.person">{{ party.person }}</p>
                    <p v-if="party.street">{{ party.street }}</p>
                    <p v-if="party.place">{{ party.place }}</p>
                </section>
            </div>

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

        <AddressTransfer v-if="invoiceAddress && messagePath" :message-path="messagePath" :state="state"
            :on-changed="onChanged" />
    </div>
</template>

<style lang="scss" scoped>
.invoice-info {
    // the (fullscreen) dialog scrolls long invoices, its button row stays on screen
    font-size: 1.25rem;
    line-height: 1.4;

    p {
        margin: 0;
    }
}

// only shown here if there is no dialog button row to move it to
.print-inline {
    margin-bottom: 1rem;
}

.columns {
    display: grid;
    grid-template-columns: minmax(0, 2fr) minmax(0, 3fr);
    gap: 0 1.5rem;
    align-items: start;

    @media (max-width: 600px) {
        grid-template-columns: minmax(0, 1fr);
    }
}

section {
    margin-bottom: 1rem;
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
