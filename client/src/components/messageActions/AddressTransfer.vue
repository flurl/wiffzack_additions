<script setup>
// Transfers the invoice address of an invoice_info message to Wiffzack (adressen_basis):
// preview what would change -> confirm -> result. The server decides everything (it re-reads
// the message and the database); in its dry-run mode nothing is written.
import { computed, inject, nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import axios from 'axios';

const props = defineProps({
    // path of the message file, e.g. "1st_floor/Rechnungsinfo/Rechnungsinfo.txt"
    messagePath: {
        type: String,
        required: true,
    },
    // persisted state of the invoice_info action (contains address_transfer once done)
    state: {
        type: Object,
        default: () => ({}),
    },
    // called after a real (not dry-run) transfer, e.g. to reload the message
    onChanged: {
        type: Function,
        default: null,
    },
});

const { t, te } = useI18n();
const config = inject('config');
// button row of the surrounding (fullscreen) ModalDialog, if any: the transfer button goes there
const footer = inject('modalFooter', null);

const FIELDS = ['name', 'first_name', 'last_name', 'street', 'zip', 'city'];

// idle | loading | preview | executing | result
const step = ref('idle');
const plan = ref(null);
const result = ref(null);
const requestError = ref(null);
const done = ref(props.state?.address_transfer ?? null);
// only the start button (in the dialog's button row) is shown: the section itself stays hidden
const onlyButton = computed(() => footer && !done.value && (step.value === 'idle' || step.value === 'loading')
    && !requestError.value);

// on small screens (800x600) the preview/result appears below the visible part of the
// scrolling dialog: bring it into view
const section = ref(null);
watch(step, async (value) => {
    if (value !== 'preview' && value !== 'result') return;
    await nextTick();
    section.value?.scrollIntoView({ block: 'start', behavior: 'smooth' });
});

const encodePath = (path) => path.split('/').map(encodeURIComponent).join('/');
const apiUrl = (kind) => `${config.backendHost}/api/address_sync/${kind}/${encodePath(props.messagePath)}`;

const fieldLabel = (field) => t(`message.address_field_${field}`);
const errorText = (error) => t(`message.address_sync_error_${error.code}`, {
    ...error.params,
    field: error.params?.field ? fieldLabel(error.params.field) : '',
});

const loadPreview = async () => {
    step.value = 'loading';
    requestError.value = null;
    try {
        const response = await axios.get(apiUrl('preview'));
        if (!response.data?.success) throw new Error(response.data?.message ?? 'preview failed');
        plan.value = response.data.data;
        if (plan.value.action === 'done') done.value = plan.value.done;
        step.value = 'preview';
    } catch (err) {
        requestError.value = err.message;
        step.value = 'idle';
    }
};

const execute = async () => {
    step.value = 'executing';
    requestError.value = null;
    try {
        const response = await axios.post(apiUrl('execute'));
        result.value = response.data?.data ?? null;
        if (!result.value) throw new Error(response.data?.message ?? 'execute failed');
        if (result.value.success && result.value.executed) {
            done.value = { action: result.value.action, wz_id: result.value.wz_id };
            props.onChanged?.();
        }
        step.value = 'result';
    } catch (err) {
        requestError.value = err.message;
        step.value = 'preview';
    }
};

const cancel = () => {
    step.value = 'idle';
    plan.value = null;
};

// known reasons are codes from the server, anything else is an SMTP error text
const mailReason = (reason) => (te(`message.address_sync_mail_reason_${reason}`)
    ? t(`message.address_sync_mail_reason_${reason}`) : reason);

const canExecute = computed(() => ['insert', 'update'].includes(plan.value?.action));
const testMode = computed(() => plan.value && !plan.value.write_enabled);
const changes = computed(() => (step.value === 'result' ? result.value?.changes : plan.value?.changes) ?? []);
const showValue = (value) => (value === '' || value == null ? '–' : value);
</script>

<template>
    <!-- the start button goes into the dialog's button row if there is one; otherwise, while
         the section only holds the button, the whole section is pinned to the bottom of the
         scrolling dialog (a sticky element can't leave its parent), so the button is visible
         even with long invoices on 800x600 screens -->
    <section ref="section" class="address-transfer" :class="{
        'pinned': !footer && !done && (step === 'idle' || step === 'loading'),
        'hidden': onlyButton,
    }">
        <!-- already transferred: no second insert/update from this message -->
        <p v-if="done && step !== 'result'" class="status done">
            <font-awesome-icon :icon="['fas', 'check']" />
            {{ t('message.address_sync_done', { wz_id: done.wz_id }) }}
        </p>

        <Teleport v-else-if="step === 'idle' || step === 'loading'" defer :to="footer" :disabled="!footer">
            <button class="transfer-button" :class="{ 'in-footer': footer }" :disabled="step === 'loading'"
                @click="loadPreview">
                <font-awesome-icon :icon="['fas', step === 'loading' ? 'spinner' : 'address-card']"
                    :spin="step === 'loading'" />
                <span>{{ t('message.address_sync_button') }}</span>
            </button>
        </Teleport>

        <template v-else>
            <p v-if="testMode && step !== 'result'" class="status test-mode">{{ t('message.address_sync_test_mode') }}</p>

            <template v-if="step === 'preview' || step === 'executing'">
                <p class="summary">
                    <template v-if="plan.action === 'insert'">{{ t('message.address_sync_will_insert') }}</template>
                    <template v-else-if="plan.action === 'update'">
                        {{ t('message.address_sync_will_update', { wz_id: plan.wz_id }) }}
                    </template>
                    <template v-else-if="plan.action === 'none'">
                        {{ t('message.address_sync_up_to_date', { wz_id: plan.wz_id }) }}
                    </template>
                </p>
            </template>

            <template v-else-if="step === 'result' && result">
                <p v-if="result.success" class="status" :class="result.executed ? 'done' : 'test-mode'">
                    <template v-if="result.action === 'insert'">
                        {{ result.executed ? t('message.address_sync_inserted', { wz_id: result.wz_id })
                            : t('message.address_sync_test_inserted') }}
                    </template>
                    <template v-else>
                        {{ result.executed ? t('message.address_sync_updated', { wz_id: result.wz_id })
                            : t('message.address_sync_test_updated', { wz_id: result.wz_id }) }}
                    </template>
                </p>
                <p class="mail-status">
                    {{ result.mail_sent ? t('message.address_sync_mail_sent')
                        : t('message.address_sync_mail_not_sent', { reason: mailReason(result.mail_error) }) }}
                </p>
            </template>

            <ul v-if="(step === 'result' ? result?.errors : plan?.errors)?.length" class="errors">
                <li v-for="(error, index) in (step === 'result' ? result.errors : plan.errors)" :key="index">
                    {{ errorText(error) }}
                </li>
            </ul>

            <table v-if="changes.length" class="changes">
                <tbody>
                    <tr v-for="change in changes" :key="change.field">
                        <th>{{ fieldLabel(change.field) }}</th>
                        <td v-if="change.old !== null" class="old">{{ showValue(change.old) }}</td>
                        <td class="new" :colspan="change.old === null ? 2 : 1">
                            <span v-if="change.old !== null" class="arrow">→</span>
                            {{ showValue(change.new) }}
                        </td>
                    </tr>
                </tbody>
            </table>

            <div v-if="step === 'preview' || step === 'executing'" class="sticky-footer confirm-buttons">
                <button class="cancel" :disabled="step === 'executing'" @click="cancel">
                    {{ t('message.cancel') }}
                </button>
                <!-- the transfer (database write + summary mail) takes a while: show that it runs -->
                <button v-if="canExecute" class="confirm" :class="{ busy: step === 'executing' }"
                    :disabled="step === 'executing'" @click="execute">
                    <font-awesome-icon v-if="step === 'executing'" :icon="['fas', 'spinner']" spin />
                    <span>{{ step === 'executing' ? t('message.address_sync_executing')
                        : testMode ? t('message.address_sync_confirm_test') : t('message.address_sync_confirm') }}</span>
                </button>
            </div>
        </template>

        <p v-if="requestError" class="errors">{{ t('message.address_sync_request_failed', { error: requestError }) }}</p>
    </section>
</template>

<style lang="scss" scoped>
.address-transfer {
    margin-top: 1.5rem;
    padding-top: 1rem;
    border-top: 2px solid $light-border;
    background-color: white;

    &.hidden {
        display: none;
    }

    &.pinned {
        position: sticky;
        bottom: 0;
        padding-bottom: 0.5rem;
    }

    p {
        margin: 0 0 0.75rem;
    }
}

.transfer-button {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    width: 100%;
    justify-content: center;
    min-height: 4.5rem;
    margin: 0;
    font-size: 1.4rem;
    // orange call to action: the address still has to be transferred
    font-weight: bold;
    background-color: $light-warning;
    border-color: color.scale($light-warning, $lightness: -40%);

    // overrides the global button hover/active colours (hover sticks on touch screens)
    &:hover,
    &:active {
        background-color: $light-warning;
    }

    &:active {
        filter: brightness(0.85);
    }

    &:disabled {
        opacity: 0.6;
    }

    &.in-footer {
        width: auto;
        padding: 0.75rem 1.25rem;
        font-size: 1.25rem;
    }
}

.status {
    padding: 0.75rem 1rem;
    border-radius: 5px;
    font-weight: bold;

    &.done {
        background-color: color.scale($light-success, $lightness: 80%);
    }

    &.test-mode {
        background-color: color.scale($light-warning, $lightness: 75%);
    }
}

.summary {
    font-weight: bold;
}

.mail-status {
    font-size: 1rem;
    color: color.scale($light-text, $lightness: 30%);
}

.errors {
    color: $light-error;
    font-weight: bold;
}

.changes {
    width: 100%;
    border-collapse: collapse;
    margin-bottom: 1rem;

    th,
    td {
        padding: 0.4rem 0.5rem;
        text-align: left;
        vertical-align: top;
        overflow-wrap: anywhere;
        border-bottom: 1px solid color.scale($light-border, $lightness: 80%);
    }

    th {
        font-size: 1rem;
        color: color.scale($light-text, $lightness: 40%);
        white-space: nowrap;
    }

    .old {
        color: color.scale($light-text, $lightness: 40%);
        text-decoration: line-through;
    }

    .new {
        font-weight: bold;
    }

    .arrow {
        font-weight: normal;
        margin-right: 0.25rem;
    }
}

// stays visible at the bottom of the scrolling dialog (800x600 screens) while content scrolls
.sticky-footer {
    position: sticky;
    bottom: 0;
    padding: 0.5rem 0;
    background-color: white;
}

.confirm-buttons {
    display: flex;
    justify-content: flex-end;
    gap: 1rem;

    button {
        display: flex;
        align-items: center;
        gap: 0.5rem;
        min-height: 4.5rem;
        margin: 0;
        font-size: 1.25rem;
    }

    // the running transfer is disabled, but must not look greyed out like an unavailable action
    .confirm.busy:disabled {
        opacity: 1;
        cursor: progress;
    }
}
</style>
