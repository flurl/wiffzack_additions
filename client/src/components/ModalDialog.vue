<script setup>
import { ref, onMounted, watch, computed, provide, useId } from 'vue';

const props = defineProps({
    show: {
        type: Boolean,
        default: false,
    },
    title: {
        type: String,
        default: 'Modal Title',
    },
    buttons: {
        type: [Object, Array],
        default: () => ({ ok: true, cancel: true }),
    },
    type: {
        type: String,
        default: 'info'
    },
    // fills the whole screen (thin border, no heading space wasted): for content-rich dialogs
    // on small (800x600) screens; the content scrolls between the edges and the button row
    fullscreen: {
        type: Boolean,
        default: false,
    },
    hideTitle: {
        type: Boolean,
        default: false,
    },
});

// Slot content can put its own buttons into the button row, left of the dialog buttons:
// <Teleport defer :to="inject('modalFooter')">...</Teleport>
const footerId = `modal-footer-${useId()}`;
provide('modalFooter', `#${footerId}`);

const emit = defineEmits(['cancel', 'ok', 'yes', 'no']);

const modal = ref(null);

const showModal = () => {
    modal.value.showModal();
};
const hideModal = () => {
    modal.value.close();
};

const normalizedButtons = computed(() => {
    if (Array.isArray(props.buttons)) {
        return props.buttons;
    }

    const buttonList = [];
    if (props.buttons.no) {
        buttonList.push({ text: 'message.no', event: 'no', class: 'cancel', icon: ['fas', 'xmark'] });
    }
    if (props.buttons.yes) {
        buttonList.push({ text: 'message.yes', event: 'yes', class: 'confirm', icon: ['fas', 'check'] });
    }
    if (props.buttons.cancel) {
        buttonList.push({ text: 'message.cancel', event: 'cancel', class: 'cancel', icon: ['fas', 'xmark'] });
    }
    if (props.buttons.ok) {
        buttonList.push({ text: 'message.OK', event: 'ok', class: 'confirm', icon: ['fas', 'check'] });
    }
    return buttonList;
});

const handleButtonClick = (eventToEmit) => {
    if (eventToEmit) {
        emit(eventToEmit);
    }
};

const onDialogCancel = (event) => {
    // This event is fired when the user presses the ESC key.
    // We emit a 'cancel' event to allow the parent to handle it,
    // for example, by setting the `show` prop to false.
    emit('cancel');
}


const showOrHideModal = () => {
    if (props.show) {
        showModal();
    } else {
        hideModal();
    }
};
watch(() => props.show, showOrHideModal);


onMounted(() => {
    showOrHideModal();
});
</script>

<template>
    <dialog ref="modal" :class="[props.type, { fullscreen: props.fullscreen }]" @cancel="onDialogCancel">
        <div class="modal-content">
            <header v-if="!props.hideTitle">
                <h2 class="modal-title">{{ title }}</h2>
            </header>
            <section>
                <slot></slot>
            </section>
            <div class="modal-buttons">
                <div :id="footerId" class="modal-buttons-start"></div>
                <button v-for="(button, index) in normalizedButtons" :key="index" :class="button.class"
                    @click="handleButtonClick(button.event)">
                    <span class="icon" v-if="button.icon">
                        <font-awesome-icon :icon="button.icon" />
                    </span>
                    <span>{{ $t(button.text) }}</span>
                </button>
            </div>
        </div>
    </dialog>
</template>

<style lang="scss" scoped>
dialog {
    &.success {
        border: 1rem solid $light-success;
    }

    &.warning {
        border: 1rem solid $light-warning;
    }

    &.error {
        border: 1rem solid $light-error;
    }

    &.info {
        border: 1rem solid $light-info;
    }

    &.question {
        border: 1rem solid $light-question;
    }

    .modal-title {
        &::before {
            display: inline-block; // Ensures proper spacing and alignment
            margin-right: 0.5em; // Space between icon and title text
            font-weight: normal; // Or bold, depending on preference
            font-size: 2em; // Relative to the title's font size
        }
    }

    &.success .modal-title::before {
        content: '✔'; // Unicode check mark
        color: $light-success;
    }

    &.warning .modal-title::before {
        content: '⚠'; // Unicode warning sign
        color: $light-warning;
    }

    &.error .modal-title::before {
        content: '✖'; // Unicode multiplication X (heavy X)
        color: $light-error;
    }

    &.info .modal-title::before {
        content: 'ℹ'; // Unicode information source
        color: $light-info;
    }

    &.question .modal-title::before {
        content: '❓'; // Unicode question mark
        color: $light-question;
    }

    .modal-buttons {
        display: flex;
        justify-content: flex-end;
        align-items: center;
        gap: 1rem;
        padding-top: 1rem;
    }

    // buttons teleported in by the slot content
    .modal-buttons-start {
        flex: 1;
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 0.75rem;

        &:empty {
            display: none;
        }
    }

    .modal-content {
        position: relative;

        header {
            padding-right: 2rem; // Space for the close button
        }
    }

    &.fullscreen {
        box-sizing: border-box;
        width: 100vw;
        height: 100vh;
        max-width: none;
        max-height: none;
        margin: 0;
        padding: 0.5rem 0.75rem;
        border-width: 0.4rem;

        .modal-content {
            display: flex;
            flex-direction: column;
            height: 100%;
        }

        // the content scrolls with the finger, the button row stays at the bottom
        section {
            flex: 1;
            min-height: 0;
            overflow-y: auto;
            touch-action: pan-y;
            overscroll-behavior: contain;
        }

        .modal-buttons {
            padding-top: 0.5rem;
            border-top: 2px solid $light-border;

            button {
                min-height: 4.5rem;
                margin: 0;
            }
        }
    }
}
</style>
