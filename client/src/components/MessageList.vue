<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'

import Header from './Header.vue';
import { useApiData } from '@/composables/useApiData';
import { useMessageTitle } from '@/utils/useMessageTitle';

const { t } = useI18n();
const route = useRoute();
const { messageTitle } = useMessageTitle();

// path segments of the current folder ([] = message root)
const segments = computed(() => {
    const folder = route.params.folder;
    if (Array.isArray(folder)) return folder;
    return folder ? [folder] : [];
});

const encodePath = (segs) => segs.map(encodeURIComponent).join('/');

const apiUrl = computed(() => segments.value.length
    ? `/api/message/list/${encodePath(segments.value)}`
    : '/api/message/list');

const title = computed(() => [t('message.messages'), ...segments.value].join(' / '));

// refetches automatically when the folder (route param) changes
const {
    data: listing,
    isLoading,
    error,
} = useApiData(apiUrl, {
    initialData: { folders: [], messages: [] },
    transformResponse: (responseData) => {
        // default missing fields so an unexpected response can't break rendering
        return {
            folders: responseData?.success ? responseData.folders ?? [] : [],
            messages: responseData?.success ? responseData.messages ?? [] : [],
        };
    }
});

</script>

<template>
    <div class="message-list">
        <Header :title="title" :loading="isLoading" :error="error" />
        <nav class="tiles">
            <RouterLink v-if="segments.length" class="button tile tile--back"
                :to="{ name: 'list_messages', params: { folder: segments.slice(0, -1) } }">
                <span class="tile-icon">⬅</span>
                <span class="tile-label">{{ t('message.back') }}</span>
            </RouterLink>
            <RouterLink v-for="folder in listing.folders" :key="`folder:${folder.path}`" class="button tile tile--folder"
                :to="{ name: 'list_messages', params: { folder: folder.path.split('/') } }">
                <span class="tile-icon">📁</span>
                <span class="tile-label">{{ folder.name }}</span>
                <span class="tile-chevron">›</span>
            </RouterLink>
            <RouterLink v-for="message in listing.messages" :key="`message:${message.path}`" class="button tile"
                :to="{ name: 'view_message', params: { msgPath: message.path.split('/') } }">
                <span class="tile-icon">📄</span>
                <span class="tile-label">{{ messageTitle(message) }}</span>
            </RouterLink>
        </nav>
        <p v-if="!isLoading && !error && !listing.folders.length && !listing.messages.length" class="empty">
            {{ t('message.no_messages') }}
        </p>
    </div>
</template>

<style lang="scss" scoped>
.message-list {
    height: 100vh;
    display: flex;
    flex-direction: column;
}

.tiles {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    touch-action: pan-y;
    overscroll-behavior: contain;
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(20rem, 1fr));
    grid-auto-rows: min-content;
    gap: 0.75rem;
    padding: 0.75rem;
}

.tile {
    // per-variant colour; hover/active only change brightness so variants keep their colour
    --tile-bg: #{$light-button-background};
    display: flex;
    align-items: center;
    gap: 1rem;
    min-height: 5rem;
    margin: 0;
    padding: 1rem 1.25rem;
    font-size: 1.5rem;
    text-align: left;
    background-color: var(--tile-bg);
    user-select: none;
    -webkit-tap-highlight-color: transparent;

    // overrides the global .button hover/active colours; hover sticks on touch screens,
    // so it only darkens on real pointers
    &:hover,
    &:active {
        background-color: var(--tile-bg);
    }

    @media (hover: hover) {
        &:hover {
            filter: brightness(0.92);
        }
    }

    &:active {
        filter: brightness(0.8);
    }
}

.tile-icon {
    font-size: 2rem;
    flex-shrink: 0;
}

.tile-label {
    flex: 1;
    overflow-wrap: anywhere;
}

.tile-chevron {
    font-size: 2.5rem;
    line-height: 1;
    flex-shrink: 0;
}

.tile--folder {
    --tile-bg: #{color.scale($light-button-background, $lightness: -15%)};
    font-weight: bold;
}

.tile--back {
    --tile-bg: #{$light-highlight};
    grid-column: 1 / -1;
}

.empty {
    padding: 1.5rem;
    font-size: 1.5rem;
    text-align: center;
}
</style>
