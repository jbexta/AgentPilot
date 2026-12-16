import qasync

from gui import system as gui_system
from plugins.workflows.bubbles import MessageBubble, MessageButton
from utils.helpers import message_button


class UserBubble(MessageBubble):
    bubble_bg_opacity = 0.15

    def __init__(self, parent, message):
        super().__init__(
            parent=parent,
            message=message,
            readonly=False,
        )

    def get_colors(self):
        text_color = gui_system.manager.config.get('display.text_color', '#ffcacdd5')
        return text_color, text_color

    @message_button('btn_resend')
    class ResendButton(MessageButton):
        def __init__(self, parent):
            super().__init__(parent=parent,
                             icon_path=':/resources/icon-send.png')

        @qasync.asyncSlot()
        async def on_clicked(self):
            if self.msg_container.parent.workflow.responding:
                return
            msg_to_send = self.msg_container.bubble.text
            if msg_to_send == '':
                return

            self.msg_container.start_new_branch()

            # Finally send the message like normal
            workflow = self.msg_container.parent.workflow
            run_workflow = workflow.config.get('options', {}).get('autorun', True)
            editing_member_id = self.msg_container.member_id
            msg_alt_turn = self.msg_container.message.alt_turn
            member = workflow.get_member_by_full_member_id(editing_member_id)
            queued = member is not None and member.config.get('_TYPE', 'agent') != 'user'
            await workflow.send_message(msg_to_send, clear_input=False, as_member_id=editing_member_id, run_workflow=run_workflow and not queued, alt_turn=msg_alt_turn)
            if queued:  # a message queued into an agent's turn: the agent runs again with it
                top_member_id = editing_member_id.split('.')[0]
                workflow.save_message('hidden', 'INTERRUPTED', top_member_id)
                if run_workflow:
                    await workflow.chat_widget.run_workflow_async(from_member_id=top_member_id)