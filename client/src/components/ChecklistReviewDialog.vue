<script setup>
import { ref, computed, watch, onMounted, onUpdated } from 'vue';
import { useI18n } from 'vue-i18n';
import Header from './Header.vue';
import ModalDialog from './ModalDialog.vue';
import { useChecklist } from '../composables/useChecklist';
import dragscroll from 'dragscroll';

const { t, locale } = useI18n();

const mode = ref('review');
const checklistCategory = ref(null);
const currentChecklistMaster = ref(null);
const selectedChecklist = ref(null);

const {
    checklistMasters,
    isLoading,
    error,
    checklistHistory,
    currentChecklistId,
    checklistAnswers,
    fetchChecklistMasters,
    fetchShiftsWithoutChecklist,
} = useChecklist({ mode, checklistCategory, currentChecklistMaster });

onMounted(async () => {
    const urlParams = new URLSearchParams(window.location.search);
    checklistCategory.value = urlParams.get('checklist_category') || null;
    await fetchChecklistMasters();
    if (checklistMasters.value.length === 1) {
        currentChecklistMaster.value = checklistMasters.value[0];
    }
    dragscroll.reset();
});

onUpdated(() => {
    dragscroll.reset();
});

const formatDate = (dateString) => {
    if (!dateString) return 'N/A';
    return new Date(dateString).toLocaleString(locale.value, { dateStyle: 'medium', timeStyle: 'short' });
};

// a checklist of another master must not stay selected (its answers would show under the wrong title)
watch(currentChecklistMaster, () => {
    selectedChecklist.value = null;
});

// select the newest checklist once the history is loaded: usually that is the one of interest
watch(checklistHistory, (history) => {
    if (!selectedChecklist.value && history.length > 0) {
        selectedChecklist.value = history[0];
    }
});

watch(selectedChecklist, (checklist) => {
    currentChecklistId.value = checklist?.id ?? null;
});

const answerCounts = computed(() => {
    const answers = checklistAnswers.value;
    return {
        total: answers.length,
        done: answers.filter(a => a.choice === true).length,
        skipped: answers.filter(a => a.choice === false).length,
        pending: answers.filter(a => a.choice === null).length,
    };
});

const answerState = (answer) => {
    if (answer.choice === true) return 'done';
    if (answer.choice === false) return 'skipped';
    return 'pending';
};

// "Dienste ohne Checkliste": read-only check of the last month's shifts
const shiftCheck = ref({ show: false, findings: [] });
const showShiftsWithoutChecklist = async () => {
    const findings = await fetchShiftsWithoutChecklist();
    if (findings !== null) {
        shiftCheck.value = { show: true, findings };
    }
};

// checkpoint_date is a plain yyyy-mm-dd date: build it locally, new Date('yyyy-mm-dd') would be UTC
const formatDay = (isoDate) => {
    const [year, month, day] = isoDate.split('-').map(Number);
    return new Date(year, month - 1, day).toLocaleDateString(locale.value,
        { weekday: 'short', day: '2-digit', month: '2-digit', year: 'numeric' });
};

// invoice times come without time zone and are local times, which new Date() assumes as well
const formatTime = (isoDateTime) => new Date(isoDateTime).toLocaleString(locale.value,
    { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });

const stateIcons = { done: 'check', skipped: 'forward', pending: 'hourglass-half' };
const stateLabels = { done: 'message.done', skipped: 'message.checklist_skipped', pending: 'message.checklist_pending' };
</script>

<template>
    <ModalDialog :show="shiftCheck.show" type="warning" :title="t('message.checklist_shift_check')"
        :buttons="{ ok: true }" fullscreen @ok="shiftCheck.show = false" @cancel="shiftCheck.show = false">
        <p v-if="shiftCheck.findings.length === 0">{{ t('message.checklist_shift_check_none') }}</p>
        <template v-else>
            <p class="shift-check-intro">{{ t('message.checklist_shift_check_intro') }}</p>
            <table class="shift-check-table">
                <thead>
                    <tr>
                        <th>{{ t('message.checklist_shift_check_day') }}</th>
                        <th>{{ t('message.checklist_category') }}</th>
                        <th>{{ t('message.checklist_shift_check_first') }}</th>
                        <th>{{ t('message.checklist_shift_check_last') }}</th>
                    </tr>
                </thead>
                <tbody>
                    <tr v-for="finding in shiftCheck.findings" :key="`${finding.checkpoint_id}-${finding.waiter}`">
                        <td>{{ formatDay(finding.checkpoint_date) }}</td>
                        <td>{{ finding.waiter }}</td>
                        <td :class="finding.start_checklist_found ? 'found' : 'missing'">
                            <font-awesome-icon :icon="['fas', finding.start_checklist_found ? 'check' : 'xmark']" />
                            {{ formatTime(finding.first_invoice) }}
                        </td>
                        <td :class="finding.end_checklist_found ? 'found' : 'missing'">
                            <font-awesome-icon :icon="['fas', finding.end_checklist_found ? 'check' : 'xmark']" />
                            {{ formatTime(finding.last_invoice) }}
                        </td>
                    </tr>
                </tbody>
            </table>
        </template>
    </ModalDialog>

    <div class="wrapper">
        <Header :title="t('message.checklist_review')" :loading="isLoading" :error="error" />
        <div class="checklists-wrapper">
            <div class="master-list dragscroll">
                <button class="new-master-btn" :disabled="isLoading" @click="showShiftsWithoutChecklist">
                    <font-awesome-icon :icon="['fas', 'triangle-exclamation']" /> {{ t('message.checklist_shift_check') }}
                </button>
                <p v-if="!isLoading && checklistMasters.length === 0" class="hint">
                    {{ t('message.checklist_no_masters') }}
                </p>
                <ul>
                    <li v-for="checklistMaster in checklistMasters" :key="checklistMaster.id"
                        @click="currentChecklistMaster = checklistMaster"
                        :class="{ selected: currentChecklistMaster?.id === checklistMaster.id }">
                        <span class="category">{{ checklistMaster.category }}</span>
                        <span class="name">{{ checklistMaster.name }}</span>
                    </li>
                </ul>
            </div>

            <div class="history-list dragscroll">
                <p v-if="!currentChecklistMaster" class="hint">{{ t('message.checklist_select_hint') }}</p>
                <p v-else-if="!isLoading && checklistHistory.length === 0" class="hint">
                    {{ t('message.checklist_no_history') }}
                </p>
                <ul v-else>
                    <li v-for="checklist in checklistHistory" :key="checklist.id"
                        @click="selectedChecklist = checklist"
                        :class="{ selected: selectedChecklist?.id === checklist.id }">
                        {{ formatDate(checklist.datum) }}
                        <span class="status-badge" :class="{ closed: checklist.completed }">
                            {{ checklist.completed ? t('message.checklist_status_closed') :
                                t('message.checklist_status_open') }}
                        </span>
                    </li>
                </ul>
            </div>

            <div class="checklist-detail" v-if="selectedChecklist">
                <div class="detail-header">
                    <h2>
                        <span class="category">{{ currentChecklistMaster?.category }} · {{ currentChecklistMaster?.name }}</span>
                        {{ formatDate(selectedChecklist.datum) }}
                        <span class="status-badge" :class="{ closed: selectedChecklist.completed }">
                            {{ selectedChecklist.completed ? t('message.checklist_status_closed') :
                                t('message.checklist_status_open') }}
                        </span>
                    </h2>
                    <p class="summary" v-if="answerCounts.total > 0">
                        {{ t('message.checklist_summary', answerCounts) }}
                    </p>
                </div>
                <div class="detail-body dragscroll">
                    <ul class="answer-list">
                        <li v-for="answer in checklistAnswers" :key="answer.id" :class="answerState(answer)">
                            <span class="question">{{ answer.question_text }}</span>
                            <span class="state" :class="answerState(answer)">
                                <font-awesome-icon :icon="['fas', stateIcons[answerState(answer)]]" />
                                {{ t(stateLabels[answerState(answer)]) }}
                            </span>
                        </li>
                    </ul>
                </div>
            </div>
            <div class="checklist-detail" v-else>
                <p class="hint centered" v-if="checklistHistory.length > 0">
                    {{ t('message.checklist_select_entry_hint') }}
                </p>
            </div>
        </div>
    </div>
</template>

<style lang="scss" scoped>
@use './checklist';

.shift-check-intro {
    margin-bottom: 0.5rem;
}

.shift-check-table {
    width: 100%;
    border-collapse: collapse;

    th,
    td {
        text-align: left;
        padding: 0.3rem 0.5rem;
        border-bottom: 1px solid color.scale($light-border, $lightness: 70%);
    }

    th {
        position: sticky;
        top: 0;
        background-color: $light-background;
    }

    .found {
        color: $light-confirm;
    }

    .missing {
        color: $light-cancel;
        font-weight: bold;
    }
}

// three columns on 800px: keep the two lists narrow
.master-list,
.history-list {
    flex-basis: 25%;
}
</style>
