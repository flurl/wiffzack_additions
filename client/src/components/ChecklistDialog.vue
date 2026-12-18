<script setup>
import { ref, computed, watch, nextTick, onMounted, onUpdated } from 'vue';
import { useI18n } from 'vue-i18n';
import Header from './Header.vue';
import ModalDialog from './ModalDialog.vue';
import dragscroll from 'dragscroll';
import { useChecklist } from '../composables/useChecklist';

const { t } = useI18n();

// 'complete' (default): fill in checklists; 'edit': maintain checklists and their items
const mode = ref('complete');
const checklistCategory = ref(null);
const currentChecklistMaster = ref(null);

const {
    checklistMasters,
    isLoading,
    error,
    checklistMasterQuestions,
    checklistAnswers,
    currentChecklistId,
    fetchChecklistMasters,
    createNewChecklistMaster,
    updateChecklistMaster,
    deleteChecklistMaster,
    removeChecklistMasterQuestion,
    saveChecklistMasterQuestions,
    createNewChecklist,
    closeChecklist,
    updateChecklistAnswer,
} = useChecklist({ mode, checklistCategory, currentChecklistMaster });

const isEditMode = computed(() => mode.value === 'edit');

// region dialogs
const infoDialog = ref({ show: false, type: 'info', title: '', text: '' });
const showInfo = (text, type = 'info') => {
    const titles = { success: 'message.success', error: 'message.error' };
    infoDialog.value = { show: true, type, title: t(titles[type] ?? 'message.checklists'), text };
};

const confirmDialog = ref({ show: false, text: '', onYes: null });
const askConfirm = (text, onYes) => {
    confirmDialog.value = { show: true, text, onYes };
};
const confirmYes = async () => {
    const action = confirmDialog.value.onYes;
    confirmDialog.value = { show: false, text: '', onYes: null };
    if (action) await action();
};
const confirmNo = () => {
    confirmDialog.value = { show: false, text: '', onYes: null };
};
// endregion

onMounted(async () => {
    const urlParams = new URLSearchParams(window.location.search);
    mode.value = urlParams.get('mode') || 'complete';
    checklistCategory.value = urlParams.get('checklist_category') || null;
    await fetchChecklistMasters();
    // with only one checklist (e.g. filtered by category) there is nothing to choose
    if (!isEditMode.value && checklistMasters.value.length === 1) {
        currentChecklistMaster.value = checklistMasters.value[0];
    }
    dragscroll.reset();
});

onUpdated(() => {
    dragscroll.reset();
});

// region complete mode
const answerCounts = computed(() => {
    const answers = checklistAnswers.value;
    return {
        total: answers.length,
        done: answers.filter(a => a.choice === true).length,
        skipped: answers.filter(a => a.choice === false).length,
        pending: answers.filter(a => a.choice === null).length,
    };
});

const progressPercent = computed(() => {
    const { total, pending } = answerCounts.value;
    return total === 0 ? 0 : Math.round(((total - pending) / total) * 100);
});

const startChecklist = async () => {
    if (!await createNewChecklist()) {
        showInfo(error.value || t('message.error_creating_checklist'), 'error');
    }
};

const doCloseChecklist = async () => {
    if (await closeChecklist()) {
        showInfo(t('message.checklist_closed'), 'success');
    } else {
        showInfo(error.value || t('message.error_closing_checklist'), 'error');
    }
};

const handleCloseChecklist = () => {
    const pending = answerCounts.value.pending;
    if (pending > 0) {
        askConfirm(t('message.checklist_confirm_close_pending', { count: pending }), doCloseChecklist);
    } else {
        doCloseChecklist();
    }
};
// endregion

// region edit mode
const draft = ref({ category: '', name: '' });
const savedSnapshot = ref('');
let newQuestionKey = 0;

const takeSnapshot = () => JSON.stringify({
    category: draft.value.category,
    name: draft.value.name,
    questions: checklistMasterQuestions.value.map(q => [q.id ?? null, q.text]),
});

const isDirty = computed(() =>
    isEditMode.value && currentChecklistMaster.value !== null && takeSnapshot() !== savedSnapshot.value);

watch(currentChecklistMaster, (master) => {
    draft.value = { category: master?.category ?? '', name: master?.name ?? '' };
    savedSnapshot.value = takeSnapshot();
});

// the question list is replaced whenever it was (re)loaded from the server: that is the saved state
watch(checklistMasterQuestions, () => {
    savedSnapshot.value = takeSnapshot();
});

const selectMaster = (master) => {
    if (currentChecklistMaster.value?.id === master.id) return;
    if (isDirty.value) {
        askConfirm(t('message.checklist_confirm_discard'), () => {
            currentChecklistMaster.value = master;
        });
    } else {
        currentChecklistMaster.value = master;
    }
};

const categories = computed(() =>
    [...new Set(checklistMasters.value.map(m => m.category))].sort());

const newMasterDialog = ref({ show: false, category: '', name: '' });

const openNewMasterDialog = () => {
    const proceed = () => {
        newMasterDialog.value = {
            show: true,
            category: checklistCategory.value || currentChecklistMaster.value?.category || '',
            name: '',
        };
    };
    if (isDirty.value) {
        askConfirm(t('message.checklist_confirm_discard'), proceed);
    } else {
        proceed();
    }
};

const createMaster = async () => {
    const category = newMasterDialog.value.category.trim();
    const name = newMasterDialog.value.name.trim();
    if (!category || !name) {
        showInfo(t('message.checklist_name_required'), 'warning');
        return;
    }
    newMasterDialog.value.show = false;
    const newId = await createNewChecklistMaster(name, category);
    if (newId === null) {
        showInfo(error.value || t('message.error_creating_checklist'), 'error');
        return;
    }
    currentChecklistMaster.value = checklistMasters.value.find(m => m.id === newId) ?? null;
};

const handleDeleteMaster = () => {
    const master = currentChecklistMaster.value;
    if (!master) return;
    askConfirm(t('message.confirm_delete_checklist', { name: master.name }), async () => {
        if (!await deleteChecklistMaster(master)) {
            showInfo(error.value || t('message.error_deleting_checklist'), 'error');
        }
    });
};

const questionList = ref(null);

const addQuestion = async () => {
    checklistMasterQuestions.value.push({ text: '', _key: `new-${newQuestionKey++}` });
    await nextTick();
    const inputs = questionList.value?.querySelectorAll('input') ?? [];
    const input = inputs[inputs.length - 1];
    input?.focus();
    input?.scrollIntoView({ block: 'nearest' });
};

const moveQuestion = (index, offset) => {
    const questions = checklistMasterQuestions.value;
    const target = index + offset;
    if (target < 0 || target >= questions.length) return;
    [questions[index], questions[target]] = [questions[target], questions[index]];
};

const saveMaster = async () => {
    const master = currentChecklistMaster.value;
    if (!master) return;
    const category = draft.value.category.trim();
    const name = draft.value.name.trim();
    if (!category || !name) {
        showInfo(t('message.checklist_name_required'), 'warning');
        return;
    }
    draft.value = { category, name };

    let success = true;
    if (category !== master.category || name !== master.name) {
        success = await updateChecklistMaster({ id: master.id, category, name });
        if (success) {
            master.category = category;
            master.name = name;
        }
    }
    if (success) {
        success = await saveChecklistMasterQuestions();
    }
    if (success) {
        showInfo(t('message.checklist_saved'), 'success');
    } else {
        showInfo(error.value || t('message.error_updating_checklist'), 'error');
    }
};
// endregion
</script>

<template>
    <ModalDialog :show="infoDialog.show" :type="infoDialog.type" :title="infoDialog.title"
        :buttons="{ ok: true }" @ok="infoDialog.show = false" @cancel="infoDialog.show = false">
        <p>{{ infoDialog.text }}</p>
    </ModalDialog>

    <ModalDialog :show="confirmDialog.show" type="question" :title="t('message.checklists')"
        :buttons="{ yes: true, no: true }" @yes="confirmYes" @no="confirmNo" @cancel="confirmNo">
        <p>{{ confirmDialog.text }}</p>
    </ModalDialog>

    <ModalDialog :show="newMasterDialog.show" type="question" :title="t('message.checklist_new_title')"
        :buttons="{ ok: true, cancel: true }" @ok="createMaster" @cancel="newMasterDialog.show = false">
        <div class="form-grid">
            <label for="new-master-category">{{ t('message.checklist_category') }}</label>
            <input id="new-master-category" type="text" list="checklist-categories"
                v-model="newMasterDialog.category">
            <label for="new-master-name">{{ t('message.checklist_name') }}</label>
            <input id="new-master-name" type="text" v-model="newMasterDialog.name" @keyup.enter="createMaster">
        </div>
    </ModalDialog>
    <datalist id="checklist-categories">
        <option v-for="category in categories" :key="category" :value="category"></option>
    </datalist>

    <div class="wrapper">
        <Header :title="t('message.checklists')" :loading="isLoading" :error="error" />
        <div class="checklists-wrapper">
            <!-- left: list of checklists -->
            <div class="master-list" :class="{ dragscroll: !isEditMode }">
                <button v-if="isEditMode" class="new-master-btn" @click="openNewMasterDialog">
                    <font-awesome-icon :icon="['fas', 'plus']" /> {{ t('message.checklist_new_title') }}
                </button>
                <p v-if="!isLoading && checklistMasters.length === 0" class="hint">
                    {{ t('message.checklist_no_masters') }}
                </p>
                <ul>
                    <li v-for="checklistMaster in checklistMasters" :key="checklistMaster.id"
                        @click="selectMaster(checklistMaster)"
                        :class="{ selected: currentChecklistMaster?.id === checklistMaster.id }">
                        <span class="category">{{ checklistMaster.category }}</span>
                        <span class="name">{{ checklistMaster.name }}</span>
                    </li>
                </ul>
            </div>

            <!-- right: selected checklist -->
            <div class="checklist-detail" v-if="!currentChecklistMaster">
                <p class="hint centered">{{ t('message.checklist_select_hint') }}</p>
            </div>

            <!-- complete mode -->
            <div class="checklist-detail" v-else-if="!isEditMode">
                <div class="detail-header">
                    <h2>
                        <span class="category">{{ currentChecklistMaster.category }}</span>
                        {{ currentChecklistMaster.name }}
                    </h2>
                    <template v-if="currentChecklistId && answerCounts.total > 0">
                        <div class="progress">
                            <div class="progress-bar" :style="{ width: `${progressPercent}%` }"></div>
                        </div>
                        <p class="summary">
                            {{ t('message.checklist_summary', answerCounts) }}
                        </p>
                    </template>
                </div>

                <div class="detail-body dragscroll">
                    <div v-if="!currentChecklistId" class="start-box">
                        <p class="hint">{{ t('message.checklist_none_open') }}</p>
                        <button class="confirm" :disabled="isLoading" @click="startChecklist">
                            <font-awesome-icon :icon="['fas', 'play']" /> {{ t('message.checklist_start') }}
                        </button>
                    </div>
                    <ul v-else class="answer-list">
                        <li v-for="answer in checklistAnswers" :key="answer.id"
                            :class="{ pending: answer.choice === null, done: answer.choice === true, skipped: answer.choice === false }">
                            <span class="question">{{ answer.question_text }}</span>
                            <span class="answer-buttons">
                                <button class="btn_done" :class="{ selected: answer.choice === true }"
                                    @click="updateChecklistAnswer(answer, true)">
                                    <font-awesome-icon :icon="['fas', 'check']" /> {{ t('message.done') }}
                                </button>
                                <button class="btn_skip" :class="{ selected: answer.choice === false }"
                                    @click="updateChecklistAnswer(answer, false)">
                                    <font-awesome-icon :icon="['fas', 'forward']" /> {{ t('message.skip') }}
                                </button>
                            </span>
                        </li>
                    </ul>
                </div>

                <div class="detail-footer" v-if="currentChecklistId">
                    <button :class="{ confirm: answerCounts.pending === 0 }" :disabled="isLoading"
                        @click="handleCloseChecklist">
                        <font-awesome-icon :icon="['fas', 'flag-checkered']" /> {{ t('message.close_checklist') }}
                    </button>
                </div>
            </div>

            <!-- edit mode -->
            <div class="checklist-detail" v-else>
                <div class="detail-header master-fields">
                    <label>
                        <span>{{ t('message.checklist_category') }}</span>
                        <input type="text" list="checklist-categories" v-model="draft.category">
                    </label>
                    <label>
                        <span>{{ t('message.checklist_name') }}</span>
                        <input type="text" v-model="draft.name">
                    </label>
                    <button class="delete icon-btn" :title="t('message.checklist_delete')"
                        @click="handleDeleteMaster">
                        <font-awesome-icon :icon="['fas', 'trash']" />
                    </button>
                </div>

                <div class="detail-body">
                    <h3>{{ t('message.checklist_questions') }}</h3>
                    <p v-if="checklistMasterQuestions.length === 0" class="hint">
                        {{ t('message.checklist_no_questions') }}
                    </p>
                    <ol class="question-list" ref="questionList">
                        <li v-for="(question, index) in checklistMasterQuestions" :key="question.id ?? question._key">
                            <span class="number">{{ index + 1 }}.</span>
                            <input type="text" v-model="question.text"
                                :placeholder="t('message.checklist_question_placeholder')"
                                @keyup.enter="index === checklistMasterQuestions.length - 1 && addQuestion()">
                            <button class="icon-btn" :disabled="index === 0" @click="moveQuestion(index, -1)">
                                <font-awesome-icon :icon="['fas', 'arrow-up']" />
                            </button>
                            <button class="icon-btn" :disabled="index === checklistMasterQuestions.length - 1"
                                @click="moveQuestion(index, 1)">
                                <font-awesome-icon :icon="['fas', 'arrow-down']" />
                            </button>
                            <button class="icon-btn delete" @click="removeChecklistMasterQuestion(question)">
                                <font-awesome-icon :icon="['fas', 'trash']" />
                            </button>
                        </li>
                    </ol>
                </div>

                <div class="detail-footer">
                    <button @click="addQuestion">
                        <font-awesome-icon :icon="['fas', 'plus']" /> {{ t('message.checklist_add_question') }}
                    </button>
                    <span class="spacer"></span>
                    <span v-if="isDirty" class="unsaved">{{ t('message.checklist_unsaved_changes') }}</span>
                    <button class="confirm" :disabled="!isDirty || isLoading" @click="saveMaster">
                        <font-awesome-icon :icon="['fas', 'floppy-disk']" /> {{ t('message.save') }}
                    </button>
                </div>
            </div>
        </div>
    </div>
</template>

<style lang="scss" scoped>
@use './checklist';
</style>
