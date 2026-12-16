import asyncio
import json
import time

from plugins.workflows.members.flow.condition import (
    build_condition_context,
    evaluate_condition,
)
from plugins.workflows.members.flow.decision import get_branches
from utils import sql


class DefaultBehavior:
    def __init__(self, workflow):
        self.workflow = workflow
        self.resume = False

    def stop(self, resume=False):
        """Signal the workflow to stop. `resume` leaves the turn open and
        marks the members it interrupts to run again when it's resumed."""
        self.workflow.stop_requested = True
        self.resume = resume

    async def start(self, from_member_id: str = None, feed_back: bool = False):
        async for key, chunk in self.receive(from_member_id, feed_back):
            pass

    async def receive(self, from_member_id: str = None, feed_back: bool = False):

        if len(self.workflow.members) == 0:
            return

        self.workflow.responding = True
        filter_role = self.workflow.config.get('options', {}).get('filter_role', 'All').lower()
        found_source = True if from_member_id is None else False
        delegate_ids = {inp['target_member_id'] for inp in self.workflow.delegate_inputs()}
        first_member = next(iter(self.workflow.members.values()))
        nested_user_id = first_member.member_id if (
            self.workflow._parent_workflow is not None
            and first_member.config.get('_TYPE', 'agent') == 'user'
        ) else None

        def get_async_members() -> list[str]:
            nonlocal found_source

            """Return member IDs whose inputs are all satisfied (or have no inputs)."""
            runnable = []
            for member_id, member in self.workflow.members.items():
                if not found_source and member.member_id == from_member_id:
                    found_source = True
                if member_id == nested_user_id:
                    continue
                if member.turn_output is not None:
                    continue
                if not found_source:
                    continue  # todo clean mechanism
                if member_id in delegate_ids:
                    continue
                if not all(
                    inp_id == nested_user_id
                    or self.workflow.members[inp_id].turn_output is not None
                    for inp_id in getattr(member, "inputs", [])
                ):
                    break
                if not conditions_pass(member_id):
                    for branch_id, branch_member in self.workflow.members.items():
                        if branch_id == member_id or self.workflow.walk_inputs_recursive(branch_id, {member_id}):
                            self.workflow.save_message(
                                'hidden', 'UNREACHABLE', branch_member.full_member_id(),
                            )
                    self.workflow.message_history.refresh_messages()
                    continue
                if getattr(member, 'break_on_run', False):
                    break
                runnable.append(member_id)

                if self.workflow.member_looper_output(member_id) is not None:
                    break #

            return runnable

        def conditions_pass(member_id) -> bool:
            context = build_condition_context(self.workflow)
            for input_info in self.workflow.config.get('inputs', []):
                config = input_info['config']
                if input_info['target_member_id'] != member_id or config.get('looper', False):
                    continue
                input_member = context['members'][input_info['source_member_id']]
                source_config = self.workflow.members[input_info['source_member_id']].config
                branches = get_branches(source_config)
                if branches and config.get('branch', branches[0]) not in get_branches(source_config, input_member['output']):
                    return False
                if not config.get('conditional', False):
                    continue
                context['input_member'] = input_member
                if not evaluate_condition(config.get('condition', 'true'), context):
                    return False
            return True

        interrupted = []

        async def run_member_task(member_id):  # todo dirty
            member = self.workflow.members[member_id]
            async for _ in member.run():
                pass
            if self.workflow.stop_requested:
                interrupted.append(member_id)

        try:
            alt_turn_state = self.workflow.message_history.alt_turn_state
            messages = self.workflow.message_history.messages
            run_start_id = messages[-1].id if messages else 0
            while True:
                runnable_member_ids = get_async_members()
                if not runnable_member_ids:
                    break  # done

                started = time.monotonic()
                messages = self.workflow.message_history.messages
                last_msg_id = messages[-1].id if messages else 0
                if len(runnable_member_ids) > 1:
                    # run all ready members concurrently, cancelling the rest once one fails
                    tasks = [
                        asyncio.ensure_future(run_member_task(member_id))
                        for member_id in runnable_member_ids
                    ]
                    try:
                        await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
                    finally:
                        for task in tasks:
                            task.cancel()
                        results = await asyncio.gather(*tasks, return_exceptions=True)
                    for result in results:
                        if isinstance(result, Exception):
                            raise result
                else:
                    # # Run individual member
                    only_member = self.workflow.members[runnable_member_ids[0]]
                    nem = self.workflow.next_expected_member()  # !looper! #
                    is_final_message = self.workflow.next_expected_is_last_member() and only_member == nem
                    try:
                        async for key, chunk in only_member.run():
                            if is_final_message and (key == filter_role or filter_role == 'all'):
                                yield key, chunk

                    except StopIteration:  # todo still needed?
                        raise NotImplementedError()
                    if self.workflow.stop_requested:
                        interrupted.append(runnable_member_ids[0])

                for member_id in runnable_member_ids:
                    full_member_id = self.workflow.members[member_id].full_member_id()
                    if not self.workflow.stop_requested and not any(
                        msg.id > last_msg_id and msg.member_id == full_member_id
                        for msg in self.workflow.message_history.messages
                    ):
                        self.workflow.ensure_context()
                        self.workflow.message_history.add(
                            'hidden', '', member_id=full_member_id)

                self.workflow.message_history.refresh_messages()
                if self.workflow.chat_widget:
                    self.workflow.chat_widget.message_collection.refresh(block_autorun=True)

                ran = [self.workflow.members[member_id] for member_id in runnable_member_ids]
                if not any(member.self_paced for member in ran):
                    await self.workflow.pace(time.monotonic() - started,
                                             lambda: min(member.speed() for member in ran))

                if self.workflow.stop_requested:
                    break

                if any(
                    getattr(self.workflow.members[member_id], 'break_on_run', False)
                    for member_id in runnable_member_ids
                ) or not self.workflow.autorun:
                    return

                run_finished = alt_turn_state != self.workflow.message_history.alt_turn_state
                if run_finished:
                    break

            # # if not self.workflow.autorun:
            # #     break

            # handle final message
            if self.workflow._parent_workflow is not None:
                final_message = self.workflow.get_final_message(run_start_id)
                if final_message:
                    full_member_id = self.workflow.full_member_id()
                    log_obj = sql.get_scalar(
                        "SELECT log FROM contexts_messages WHERE id = ?",
                        (final_message.id,),
                    )
                    self.workflow.save_message(
                        final_message.role,
                        final_message.content,
                        full_member_id,
                        json.loads(log_obj)
                    )

        finally:
            mh = self.workflow.message_history
            members = self.workflow.get_members()
            if self.resume:
                for member_id in interrupted:
                    mh.add('hidden', 'INTERRUPTED', member_id=self.workflow.members[member_id].full_member_id())
            elif self.workflow.stop_requested and self.workflow.config.get('options', {}).get('stop_ends_turn', False):
                for m in members:
                    if m.turn_output is None:
                        mh.add('hidden', '', member_id=m.full_member_id())
            if all(m.turn_output is not None for m in members):
                if self.workflow._parent_workflow is None:
                    mh.alt_turn_state = 1 - mh.alt_turn_state
                for m in members:
                    m.turn_output = None
            self.workflow.stop_requested = False
            self.resume = False
            self.workflow.responding = False