// Registry of message actions.
//
// A message folder containing "<type>.json" (e.g. attached to an imported mail) gets an
// action of that type; the server only reports the types listed in
// server/lib/messages.py ACTION_TYPES. MessageView shows a button for every action with an
// entry here and calls `run(data, ctx)` with the parsed JSON when it is tapped.
//
// ctx:
//   t                          - vue-i18n translate function
//   showDialog({ title, body, type }) - opens the message view's info dialog
//
// To add an action: add the type to ACTION_TYPES on the server, add an entry here and
// add its label to the i18n messages in main.js (en + de).

export const messageActions = {
    invoice_info: {
        labelKey: 'message.action_invoice_info',
        icon: ['fas', 'file-invoice'],
        // placeholder until the real invoice action exists: show the data
        run: (data, { t, showDialog }) => {
            showDialog({
                title: t('message.action_invoice_info'),
                body: JSON.stringify(data, null, 2),
                type: 'info',
            });
        },
    },
};
