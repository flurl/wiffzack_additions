// Prints a server-side document (server/lib/document_print.py DOCUMENTS) on the receipt
// printer of this terminal: the server spools it to spool/<terminal>/.
import { getCurrentInstance, inject, ref } from 'vue';
import axios from 'axios';

export function usePrintDocument() {
    const config = inject('config');
    // the terminal (= spool folder) is the name in this terminal's config (as in
    // InvoicePrintDialog); must be called from a component's setup
    const terminal = getCurrentInstance()?.appContext.config.globalProperties.$terminalConfig?.name;

    const isPrinting = ref(false);
    const printed = ref(false);
    const error = ref(null);

    // document: name of the document, params: its parameters (e.g. { message_path })
    const printDocument = async (document, params = {}) => {
        isPrinting.value = true;
        printed.value = false;
        error.value = null;
        try {
            const response = await axios.post(
                `${config.backendHost}/api/print/document/${encodeURIComponent(document)}`,
                { terminal, params });
            if (!response.data?.success) throw new Error(response.data?.message ?? 'print failed');
            printed.value = true;
        } catch (err) {
            error.value = err.message;
        } finally {
            isPrinting.value = false;
        }
    };

    return { printDocument, isPrinting, printed, error };
}
