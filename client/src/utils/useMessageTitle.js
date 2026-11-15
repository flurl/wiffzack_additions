// useMessageTitle.js
import { useI18n } from 'vue-i18n';

// Display title of a message: date-bound messages get their date appended,
// e.g. "Weihnachtsfeier (24.12.2026)".
export function useMessageTitle() {
    const { locale } = useI18n();

    // "YYYY-MM-DD" -> localized date; parsed as a local date to avoid UTC day shifts
    const formatDate = (isoDate) => {
        const [year, month, day] = isoDate.split('-').map(Number);
        return new Intl.DateTimeFormat(locale.value, { day: '2-digit', month: '2-digit', year: 'numeric' })
            .format(new Date(year, month - 1, day));
    };

    const messageTitle = (message) => {
        if (!message) return '';
        return message.valid_from ? `${message.name} (${formatDate(message.valid_from)})` : message.name;
    };

    return { formatDate, messageTitle };
}
