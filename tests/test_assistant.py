import anthropic
import httpx

from app.assistant import FALLBACK_BETA, ClaudeAssistant, Conversation, DemoAssistant
from tests.conftest import FakeClaudeClient, message, text_block, tool_use_block


def make_claude(restaurant, repository, responses, model="claude-opus-5-5"):
    client = FakeClaudeClient(responses)
    return ClaudeAssistant(restaurant, repository, model, "low", client), client


def test_claude_tool_calls_update_the_order(restaurant, repository):
    assistant, client = make_claude(
        restaurant,
        repository,
        [
            message(
                "tool_use",
                tool_use_block("t1", "add_to_order", {"item_id": "seco-de-pollo", "quantity": 2, "notes": ""}),
                tool_use_block("t2", "add_to_order", {"item_id": "pizza", "quantity": 1, "notes": ""}),
            ),
            message("end_turn", text_block("Agregué 2 secos de pollo. No tenemos pizza.")),
        ],
    )
    conversation = Conversation()

    reply = assistant.reply(conversation, "Quiero 2 seco de pollo y una pizza")

    assert reply.text == "Agregué 2 secos de pollo. No tenemos pizza."
    assert reply.order["total"] == "$17.00"
    # Both tool results go back together, in one user message, the failed one flagged.
    tool_results = client.requests[1]["messages"][-1]["content"]
    assert [result["tool_use_id"] for result in tool_results] == ["t1", "t2"]
    assert [result["is_error"] for result in tool_results] == [False, True]


def test_claude_request_uses_the_configured_model_effort_tools_and_fallbacks(restaurant, repository):
    assistant, client = make_claude(restaurant, repository, [message("end_turn", text_block("Hola"))])

    assistant.reply(Conversation(), "Hola")

    request = client.requests[0]
    assert request["model"] == "claude-opus-5-5"
    assert request["output_config"] == {"effort": "low"}
    assert request["betas"] == [FALLBACK_BETA]
    assert request["fallbacks"] == "default"
    assert request["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert {tool["name"] for tool in request["tools"]} >= {"get_menu", "add_to_order", "place_order"}


def test_models_without_fallback_support_are_called_without_them(restaurant, repository):
    assistant, client = make_claude(
        restaurant, repository, [message("end_turn", text_block("Hola"))], model="claude-haiku-5-5"
    )
    assistant.reply(Conversation(), "Hola")
    assert "fallbacks" not in client.requests[0]


def test_history_keeps_the_assistant_content_unchanged(restaurant, repository):
    thinking = text_block("")
    thinking.type = "thinking"
    answer = message("end_turn", thinking, text_block("Hola"))
    assistant, _ = make_claude(restaurant, repository, [answer])
    conversation = Conversation()

    assistant.reply(conversation, "Hola")

    assert conversation.history[-1] == {"role": "assistant", "content": answer.content}


def test_a_refused_turn_is_dropped_so_the_next_message_still_works(restaurant, repository):
    assistant, _ = make_claude(restaurant, repository, [message("refusal")])
    conversation = Conversation()

    reply = assistant.reply(conversation, "algo fuera de lugar")

    assert "no puedo ayudarte" in reply.text
    assert conversation.history == []


def test_api_errors_give_a_friendly_message_and_keep_history_clean(restaurant, repository):
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    error = anthropic.APIConnectionError(request=request)
    assistant, _ = make_claude(restaurant, repository, [error])
    conversation = Conversation()

    reply = assistant.reply(conversation, "Hola")

    assert "problema técnico" in reply.text
    assert conversation.history == []


def test_tool_loop_stops_after_too_many_rounds(restaurant, repository):
    looping = [message("tool_use", tool_use_block(f"t{i}", "view_order", {})) for i in range(10)]
    assistant, client = make_claude(restaurant, repository, looping)

    reply = assistant.reply(Conversation(), "Hola")

    assert "repites" in reply.text
    assert len(client.requests) == 8


def test_demo_assistant_takes_a_full_order(restaurant, repository):
    assistant = DemoAssistant(restaurant, repository)
    conversation = Conversation()

    assistant.reply(conversation, "Quiero 2 seco de pollo")
    assistant.reply(conversation, "y una limonada")
    added = assistant.reply(conversation, "agrega una limonada")
    placed = assistant.reply(conversation, "Confirmo a nombre de Ana Pérez a las 19:30")

    assert "$19.50" in added.text
    assert placed.placed_order["customer_name"] == "Ana Pérez"
    assert placed.placed_order["pickup_time"] == "19:30"
    assert conversation.cart.is_empty


def test_demo_assistant_adds_several_items_from_one_message(restaurant, repository):
    assistant = DemoAssistant(restaurant, repository)
    conversation = Conversation()

    reply = assistant.reply(conversation, "Quiero 2 llapingachos, una limonada y una torta tres leches")

    assert reply.order["total"] == "$24.50"
    assert len(reply.order["lines"]) == 3


def test_demo_assistant_does_not_read_numbers_inside_item_names(restaurant, repository):
    assistant = DemoAssistant(restaurant, repository)

    reply = assistant.reply(Conversation(), "agrega torta tres leches")

    assert reply.order["lines"][0]["quantity"] == 1


def test_demo_assistant_answers_hours_menu_and_faq(restaurant, repository):
    assistant = DemoAssistant(restaurant, repository)
    conversation = Conversation()

    assert "12:00" in assistant.reply(conversation, "¿Cuál es el horario?").text
    assert "Limonada natural" in assistant.reply(conversation, "¿Qué bebidas tienen?").text
    assert "transferencia" in assistant.reply(conversation, "¿Cómo puedo pagar?").text
    assert "transferencia" in assistant.reply(conversation, "¿Aceptan transferencia?").text
    assert "retirar" in assistant.reply(conversation, "¿Hacen envíos a domicilio?").text
