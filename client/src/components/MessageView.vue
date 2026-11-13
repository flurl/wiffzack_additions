<script setup>
import { computed, inject } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'

import Header from './Header.vue';
import { useApiData } from '@/composables/useApiData';

const { t } = useI18n();
const config = inject('config');
const route = useRoute();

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
} = useApiData(apiUrl, {
    initialData: null,
    transformResponse: (responseData) => {
        // Extract the single message object
        return responseData?.success ? responseData.data.message : null;
    }
});

// folder the message is listed in, as route param segments
const parentFolder = computed(() => message.value?.folder ? message.value.folder.split('/') : []);

</script>

<template>
    <div class="wrapper">
        <Header :title="message?.name" :loading="isLoading" :error="error" />
        <template v-if="message">
            <RouterLink class="button back-button" :to="{ name: 'list_messages', params: { folder: parentFolder } }">
                <span class="back-icon">⬅</span>
                <span>{{ t('message.back') }}</span>
            </RouterLink>
            <div v-if="message.type === 'txt'" class="message-content">
                <pre class="message-text">{{ message.content }}</pre>
            </div>
            <iframe v-else-if="message.type === 'html'" class="message-content message-iframe"
                :src="`${config.backendHost}/message/html/${encodePath(message.path.split('/'))}`"></iframe>
        </template>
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
