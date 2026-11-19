// Registry of message actions.
//
// A message folder containing "<type>.json" (e.g. attached to an imported mail) gets an
// action of that type; the server only reports the types listed in
// server/lib/messages.py ACTION_TYPES. MessageView shows a button for every action with an
// entry here and calls `run(data, ctx)` with the parsed JSON when it is tapped.
//
// ctx:
//   t                          - vue-i18n translate function
//   message                    - the message (path, name, ...)
//   action                     - the action ({ type, data, state }), state = persisted results
//   reload()                   - reloads the message (e.g. after the action changed its state)
//   showDialog({ title, body, component, props, type, fullscreen }) - opens the message view's
//                              dialog, showing either the text `body` or `component` with `props`;
//                              fullscreen: no title, fills the screen (800x600 terminals)
//
// To add an action: add the type to ACTION_TYPES on the server, add an entry here and
// add its label to the i18n messages in main.js (en + de).

import InvoiceInfo from '@/components/messageActions/InvoiceInfo.vue';

export const messageActions = {
    invoice_info: {
        labelKey: 'message.action_invoice_info',
        icon: ['fas', 'file-invoice'],
        // shows event, address/organizer and invoice items; transfers the invoice address to Wiffzack
        run: (data, { t, showDialog, message, action, reload }) => {
            showDialog({
                title: t('message.action_invoice_info'),
                component: InvoiceInfo,
                props: { data, messagePath: message.path, state: action.state ?? {}, onChanged: reload },
                type: 'info',
                fullscreen: true,
            });
        },
    },
};
