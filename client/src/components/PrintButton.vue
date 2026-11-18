<script setup>
// Button that prints a server-side document on this terminal's receipt printer
// (see usePrintDocument) and shows the printing / done / error state next to it.
import { useI18n } from 'vue-i18n'

import { usePrintDocument } from '@/composables/usePrintDocument';

const props = defineProps({
    // document name, see server/lib/document_print.py DOCUMENTS
    document: {
        type: String,
        required: true,
    },
    // document parameters, e.g. { message_path: '...' }
    params: {
        type: Object,
        default: () => ({}),
    },
});

const { t } = useI18n();
const { printDocument, isPrinting, printed, error } = usePrintDocument();
</script>

<template>
    <div class="print">
        <button class="print-button" :disabled="isPrinting" @click="printDocument(props.document, props.params)">
            <font-awesome-icon :icon="['fas', isPrinting ? 'spinner' : 'print']" :spin="isPrinting" />
            <span>{{ t('message.print') }}</span>
        </button>
        <span v-if="isPrinting" class="status">{{ t('message.print_running') }}</span>
        <span v-else-if="error" class="status error">{{ t('message.print_error', { error }) }}</span>
        <span v-else-if="printed" class="status done">{{ t('message.print_done') }}</span>
    </div>
</template>

<style lang="scss" scoped>
.print {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.75rem 1rem;
    margin-bottom: 1.5rem;
}

.print-button {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    min-height: 5rem;
    margin: 0;
    padding: 1rem 1.5rem;
    font-size: 1.5rem;
    user-select: none;
    -webkit-tap-highlight-color: transparent;

    &:disabled {
        opacity: 0.6;
    }
}

.status {
    font-size: 1.25rem;
}

.done {
    color: $light-success;
}

.error {
    color: $light-error;
    overflow-wrap: anywhere;
}
</style>
