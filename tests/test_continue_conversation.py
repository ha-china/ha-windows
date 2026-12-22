"""Tests for the continue conversation preference and its switch entity."""

from aioesphomeapi.api_pb2 import (
    ListEntitiesRequest,
    ListEntitiesSwitchResponse,
    SubscribeHomeAssistantStatesRequest,
    SwitchCommandRequest,
    SwitchStateResponse,
)

from src.core.models import Preferences
from src.sensors.continue_conversation_switch import ContinueConversationSwitchEntity


class TestContinueConversationSwitchEntity:
    def _entity(self):
        calls = []
        entity = ContinueConversationSwitchEntity(
            key=900,
            name="Continue Conversation",
            object_id="continue_conversation",
            get_enabled=lambda: calls[-1] if calls else False,
            set_enabled=calls.append,
        )
        return entity, calls

    def test_command_updates_state_and_calls_setter(self):
        entity, calls = self._entity()
        responses = list(entity.handle_message(SwitchCommandRequest(key=900, state=True)))

        assert calls == [True]
        assert len(responses) == 1
        assert isinstance(responses[0], SwitchStateResponse)
        assert responses[0].key == 900
        assert responses[0].state is True

    def test_other_keys_ignored(self):
        entity, calls = self._entity()

        assert list(entity.handle_message(SwitchCommandRequest(key=123, state=True))) == []
        assert calls == []

    def test_list_entities_yields_definition(self):
        entity, _ = self._entity()
        definitions = list(entity.handle_message(ListEntitiesRequest()))

        assert len(definitions) == 1
        assert isinstance(definitions[0], ListEntitiesSwitchResponse)
        assert definitions[0].object_id == "continue_conversation"
        assert definitions[0].key == 900

    def test_subscribe_syncs_current_state(self):
        entity, calls = self._entity()
        calls.append(True)

        states = list(entity.handle_message(SubscribeHomeAssistantStatesRequest()))

        assert len(states) == 1
        assert states[0].state is True


class TestContinueConversationPreference:
    def test_default_off(self):
        assert Preferences().continue_conversation is False
