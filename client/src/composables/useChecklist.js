// src/composables/useChecklist.js
import { ref, inject, watch } from 'vue';
import axios from 'axios';

/**
 * Shared state + API calls for the checklist screens.
 *
 * mode: 'complete' (fill in checklists), 'edit' (maintain masters/questions) or 'review' (history).
 * The watchers below load whatever the current mode needs when the selected master changes.
 */
export function useChecklist(options = {}) {
    const { mode, checklistCategory, currentChecklistMaster } = options;

    const config = inject('config');
    const api = (path) => `${config.backendHost}/api/checklist/${path}`;

    const checklistMasters = ref([]);
    const isLoading = ref(false);
    const error = ref(null);

    const checklistMasterQuestions = ref([]);
    const deletedQuestionIds = ref([]);
    const currentChecklistId = ref(null);
    const checklistAnswers = ref([]);
    const checklistHistory = ref([]);

    // count running requests, so nested/parallel requests don't switch the spinner off early
    let runningRequests = 0;

    // runs requestFunc with loading/error handling; returns true on success
    const executeRequest = async (requestFunc) => {
        runningRequests++;
        isLoading.value = true;
        error.value = null;
        try {
            await requestFunc();
            return true;
        } catch (err) {
            error.value = err.message || 'An error occurred.';
            console.error(err);
            return false;
        } finally {
            runningRequests--;
            isLoading.value = runningRequests > 0;
        }
    };

    const asArray = (response) => (Array.isArray(response.data?.data) ? response.data.data : []);

    const fetchChecklistMasters = () => executeRequest(async () => {
        const url = checklistCategory?.value
            ? api(`master/list/category/${encodeURIComponent(checklistCategory.value)}`)
            : api('master/list');
        checklistMasters.value = asArray(await axios.get(url));
    });

    // returns the new master's id, or null on failure
    const createNewChecklistMaster = async (name, category) => {
        let newId = null;
        await executeRequest(async () => {
            const response = await axios.post(api('master/new'), { name, category });
            if (!response.data?.success) throw new Error('Creating the checklist failed.');
            newId = response.data.data?.id ?? null;
            await fetchChecklistMasters();
        });
        return newId;
    };

    const updateChecklistMaster = (master) => executeRequest(async () => {
        await axios.post(api(`master/update/${master.id}`), {
            name: master.name,
            category: master.category,
        });
    });

    // no confirmation here: the calling component asks the user first
    const deleteChecklistMaster = (master) => executeRequest(async () => {
        const response = await axios.get(api(`master/delete/${master.id}`));
        if (!response.data?.success) throw new Error('Deleting the checklist failed.');
        if (currentChecklistMaster.value?.id === master.id) {
            currentChecklistMaster.value = null;
        }
        await fetchChecklistMasters();
    });

    const fetchChecklistMasterQuestions = async () => {
        const masterId = currentChecklistMaster.value?.id;
        if (!masterId) return;
        await executeRequest(async () => {
            const questions = asArray(await axios.get(api(`master/${masterId}/questions`)));
            // ignore late answers for a master that is no longer selected
            if (currentChecklistMaster.value?.id !== masterId) return;
            deletedQuestionIds.value = [];
            checklistMasterQuestions.value = questions;
        });
    };

    const removeChecklistMasterQuestion = (question) => {
        const index = checklistMasterQuestions.value.indexOf(question);
        if (index === -1) return;
        checklistMasterQuestions.value.splice(index, 1);
        if (question.id !== undefined) {
            deletedQuestionIds.value.push(question.id);
        }
    };

    // saves order/text of all questions, creates new ones and deletes removed (or emptied) ones
    const saveChecklistMasterQuestions = async () => {
        const masterId = currentChecklistMaster.value?.id;
        if (!masterId) return false;
        const success = await executeRequest(async () => {
            for (const id of deletedQuestionIds.value) {
                await axios.get(api(`question/delete/${id}`));
            }
            deletedQuestionIds.value = [];
            let order = 0;
            for (const question of checklistMasterQuestions.value) {
                const text = question.text.trim();
                if (text === '') {
                    if (question.id !== undefined) {
                        await axios.get(api(`question/delete/${question.id}`));
                    }
                    continue;
                }
                const payload = { text, order: order++, master_id: masterId };
                if (question.id !== undefined) {
                    await axios.post(api(`question/update/${question.id}`), payload);
                } else {
                    await axios.post(api('question/new'), payload);
                }
            }
        });
        // reload in any case, so the list shows what is really stored
        await fetchChecklistMasterQuestions();
        return success;
    };

    const fetchLatestChecklist = async () => {
        const masterId = currentChecklistMaster.value?.id;
        if (!masterId) return;
        await executeRequest(async () => {
            const response = await axios.get(api(`latest/${masterId}`));
            if (currentChecklistMaster.value?.id !== masterId) return;
            currentChecklistId.value = response.data?.success ? response.data.data.id : null;
        });
    };

    const createNewChecklist = async () => {
        const masterId = currentChecklistMaster.value?.id;
        if (!masterId) return false;
        const success = await executeRequest(async () => {
            await axios.get(api(`new_from_master/${masterId}`));
        });
        await fetchLatestChecklist();
        return success;
    };

    const closeChecklist = async () => {
        const checklistId = currentChecklistId.value;
        if (!checklistId) return false;
        let closed = false;
        await executeRequest(async () => {
            const response = await axios.get(api(`close/${checklistId}`));
            closed = !!response.data?.success;
        });
        if (closed) {
            await fetchLatestChecklist();
        }
        return closed;
    };

    const fetchChecklistAnswers = async () => {
        const checklistId = currentChecklistId.value;
        if (!checklistId) {
            checklistAnswers.value = [];
            return;
        }
        await executeRequest(async () => {
            const answers = asArray(await axios.get(api(`answers/${checklistId}`)));
            if (currentChecklistId.value !== checklistId) return;
            checklistAnswers.value = answers;
        });
    };

    const fetchChecklistHistory = async () => {
        const masterId = currentChecklistMaster.value?.id;
        if (!masterId) return;
        await executeRequest(async () => {
            const history = asArray(await axios.get(api(`history/${masterId}`)));
            if (currentChecklistMaster.value?.id !== masterId) return;
            checklistHistory.value = history;
        });
    };

    // read-only check on the server: shifts of the last month without closed start/end checklists
    const fetchShiftsWithoutChecklist = async () => {
        let findings = null;
        await executeRequest(async () => {
            const response = await axios.get(api('shifts_without_checklist'));
            if (!response.data?.success) throw new Error('Checking the shifts failed.');
            findings = asArray(response);
        });
        return findings;
    };

    // tapping the already selected choice again resets the answer to "open"
    const updateChecklistAnswer = async (answer, choice) => {
        const previous = answer.choice;
        answer.choice = previous !== choice ? choice : null;
        const success = await executeRequest(async () => {
            const response = await axios.post(api(`answer/update/${answer.id}`), {
                choice: answer.choice,
                checklist_id: answer.checklist_id,
                question_text: answer.question_text,
            });
            if (!response.data?.success) throw new Error('Saving the answer failed.');
        });
        if (!success) {
            answer.choice = previous; // show the state that is actually stored
        }
    };

    watch(currentChecklistMaster, (newMaster) => {
        // clear the old master's data right away, so it is never shown under the new title
        if (mode.value === 'edit') {
            checklistMasterQuestions.value = [];
            deletedQuestionIds.value = [];
            if (newMaster?.id) fetchChecklistMasterQuestions();
        } else if (mode.value === 'review') {
            checklistHistory.value = [];
            currentChecklistId.value = null;
            if (newMaster?.id) fetchChecklistHistory();
        } else { // 'complete' mode
            currentChecklistId.value = null;
            if (newMaster?.id) fetchLatestChecklist();
        }
    });

    watch(currentChecklistId, (newId) => {
        checklistAnswers.value = [];
        if (newId) fetchChecklistAnswers();
    });

    return {
        // State
        checklistMasters,
        isLoading,
        error,
        checklistMasterQuestions,
        checklistAnswers,
        currentChecklistId,
        checklistHistory,

        // Methods
        fetchChecklistMasters,
        createNewChecklistMaster,
        updateChecklistMaster,
        deleteChecklistMaster,
        fetchChecklistMasterQuestions,
        removeChecklistMasterQuestion,
        saveChecklistMasterQuestions,
        createNewChecklist,
        closeChecklist,
        updateChecklistAnswer,
        fetchShiftsWithoutChecklist,
    };
}
