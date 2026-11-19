<script setup>
import { computed, inject, markRaw, ref } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'

import Header from './Header.vue';
import ModalDialog from './ModalDialog.vue';
import { messageActions } from '@/messageActions';
import { useApiData } from '@/composables/useApiData';
import { useMessageTitle } from '@/utils/useMessageTitle';

const { t } = useI18n();
const config = inject('config');
const route = useRoute();
const { messageTitle } = useMessageTitle();

// path segments of the message file
const segments = computed(() => {
    const msgPath = route.params.msgPath;
    return Array.isArray(msgPath) ? msgPath : [msgPath];
});

const encodePath = (segs) => segs.map(encodeURIComponent).join('/');

const apiUrl = computed(() => `/api/message/${encodePath(segments.value)}`);

const {
    data: message,
    isLoading,
    error,
    fetchData: reloadMessage,
} = useApiData(apiUrl, {
    initialData: null,
    transformResponse: (responseData) => {
        // Extract the single message object
        return responseData?.success ? responseData.data.message : null;
    }
});

// folder the message is listed in, as route param segments
const parentFolder = computed(() => message.value?.folder ? message.value.folder.split('/') : []);

// actions of this message that the client knows how to run
const availableActions = computed(() => (message.value?.actions ?? [])
    .filter((action) => messageActions[action.type])
    .map((action) => ({ ...action, def: messageActions[action.type] })));

// an action shows either plain text (body) or its own component (component + props);
// fullscreen hides the title and fills the screen (for content-rich components)
const dialog = ref({ show: false, title: '', body: '', component: null, props: {}, type: 'info', fullscreen: false });
const showDialog = ({ title, body = '', component = null, props = {}, type = 'info', fullscreen = false }) => {
    dialog.value = {
        show: true, title, body, component: component && markRaw(component), props, type, fullscreen,
    };
};
const closeDialog = () => {
    dialog.value.show = false;
};

const runAction = (action) => action.def.run(action.data, {
    t, showDialog, message: message.value, action, reload: reloadMessage,
});

</script>

<template>
    <div class="wrapper">
        <Header :title="messageTitle(message)" :loading="isLoading" :error="error" />
        <template v-if="message">
            <RouterLink class="button back-button" :to="{ name: 'list_messages', params: { folder: parentFolder } }">
                <span class="back-icon">⬅</span>
                <span>{{ t('message.back') }}</span>
            </RouterLink>
            <div v-if="availableActions.length" class="actions">
                <button v-for="action in availableActions" :key="action.type" class="action-button"
                    @click="runAction(action)">
                    <font-awesome-icon v-if="action.def.icon" :icon="action.def.icon" />
                    <span>{{ t(action.def.labelKey) }}</span>
                </button>
            </div>
            <div v-if="message.type === 'txt'" class="message-content">
                <pre class="message-text">{{ message.content }}</pre>
            </div>
            <iframe v-else-if="message.type === 'html'" class="message-content message-iframe"
                :src="`${config.backendHost}/message/html/${encodePath(message.path.split('/'))}`"></iframe>
        </template>
        <ModalDialog :show="dialog.show" :title="dialog.title" :type="dialog.type" :buttons="{ ok: true }"
            :fullscreen="dialog.fullscreen" :hide-title="dialog.fullscreen" @ok="closeDialog" @cancel="closeDialog">
            <component v-if="dialog.component" :is="dialog.component" v-bind="dialog.props" />
            <pre v-else class="dialog-body">{{ dialog.body }}</pre>
        </ModalDialog>
    </div>
</template>

<style lang="scss" scoped>
.wrapper {
    height: 100vh;
    display: flex;
    flex-direction: column;
}

.back-button {
    display: flex;
    align-items: center;
    gap: 1rem;
    min-height: 5rem;
    margin: 0.75rem;
    padding: 1rem 1.25rem;
    font-size: 1.5rem;
    background-color: $light-highlight;
    user-select: none;
    -webkit-tap-highlight-color: transparent;

    // overrides the global .button hover/active colours (hover sticks on touch screens)
    &:hover,
    &:active {
        background-color: $light-highlight;
    }

    &:active {
        filter: brightness(0.8);
    }
}

.actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.75rem;
    margin: 0 0.75rem 0.75rem;
}

.action-button {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    min-height: 5rem;
    margin: 0;
    padding: 1rem 1.5rem;
    font-size: 1.5rem;
    user-select: none;
    -webkit-tap-highlight-color: transparent;
}

.dialog-body {
    font-family: inherit;
    font-size: 1.25rem;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    max-height: 60vh;
    overflow-y: auto;
}

.back-icon {
    font-size: 2rem;
}

// fills the remaining height and scrolls with the finger
.message-content {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    touch-action: pan-y;
    overscroll-behavior: contain;
}

.message-text {
    margin: 0;
    padding: 1rem 1.5rem 3rem;
    font-family: inherit;
    font-size: 1.5rem;
    line-height: 1.5;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}

.message-iframe {
    width: 100%;
    border: none;
}
</style>
