import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:helix_mobile/core/models/protocol_message.dart';
import 'package:helix_mobile/core/session/helix_session.dart';
import 'package:helix_mobile/core/transport/helix_transport.dart';

void main() {
  test('requests skill suggestions over a direct desktop session', () async {
    final transport = _SkillsTransport();
    final session = HelixSession(transport);

    final skills = await session.requestSkills();

    expect(transport.sent.single.type, 'GET_SKILLS');
    expect(skills.single['name'], 'research');
    await session.close();
  });

  test('loads available models over a direct desktop session', () async {
    final transport = _SkillsTransport();
    final session = HelixSession(transport);

    final models = await session.requestModels();

    expect(transport.sent.single.type, 'GET_MODELS');
    expect(models.single['provider'], 'copilot');
    await session.close();
  });

  test('correlates available model requests over the relay', () async {
    final transport = _SkillsTransport();
    final session = HelixSession(transport, relaySkillsRequests: true);

    final pending = session.requestModels();
    final request = transport.sent.single;
    expect(request.type, 'MODELS_REQUEST');
    expect(request.requestId, isNull);

    transport.respond(HelixMessage(
      type: 'models_response',
      payload: {
        'correlation_id': request.payload['correlation_id'],
        'models': [
          {
            'id': 'copilot-auto',
            'provider': 'copilot',
            'display_name': 'Copilot Auto',
          },
        ],
      },
    ));

    expect((await pending).single['id'], 'copilot-auto');
    await session.close();
  });

  test('applies keyless model selection through the relay', () async {
    final transport = _SkillsTransport();
    final session = HelixSession(transport, relaySkillsRequests: true);

    final pending = session.saveModelSelection(
      modelId: 'copilot-auto',
      providerId: 'copilot',
    );
    final request = transport.sent.single;
    expect(request.type, 'MODEL_SELECTION_REQUEST');
    expect(request.payload['model_id'], 'copilot-auto');
    expect(request.payload['provider_id'], 'copilot');

    transport.respond(HelixMessage(
      type: 'model_selection_response',
      payload: {
        'correlation_id': request.payload['correlation_id'],
        'success': true,
      },
    ));

    await pending;
    await session.close();
  });

  test('requests the relay skill catalog without forwarding arbitrary payload',
      () async {
    final transport = _SkillsTransport();
    final session = HelixSession(transport, relaySkillsRequests: true);

    expect(await session.requestSkills(), isEmpty);
    expect(transport.sent.single.type, 'SKILLS_REQUEST');
    expect(transport.sent.single.requestId, isNull);
    await session.close();
  });

  test('requests subagent data over a direct desktop session', () async {
    final transport = _SkillsTransport();
    final session = HelixSession(transport);

    final profiles = await session.requestSubagents('list_profiles');

    expect(transport.sent.single.type, 'GET_SUBAGENT_PROFILES');
    expect(profiles['items'], isEmpty);
    await session.close();
  });

  test('correlates relay subagent responses and exposes browser controls',
      () async {
    final transport = _SkillsTransport();
    final session = HelixSession(transport, relaySkillsRequests: true);

    final pending = session.requestSubagents('chat',
        profileId: 'research', message: 'Summarize this');
    final request = transport.sent.single;
    expect(request.type, 'SUBAGENT_QUERY');
    expect(request.payload['action'], 'chat');
    expect(request.payload['profile_id'], 'research');

    transport.respond(HelixMessage(
      type: 'subagent_response',
      payload: {
        'correlation_id': request.payload['correlation_id'],
        'result': {'response': 'Ready'},
      },
    ));
    expect(await pending, {'response': 'Ready'});

    await session.setBrowserLivePaused(true);
    expect(transport.sent.last.type, 'BROWSER_LIVE_CONTROL');
    expect(transport.sent.last.payload['paused'], isTrue);
    await session.close();
  });

  test('does not send browser live controls over SSH sessions', () async {
    final session = HelixSession(_SkillsTransport());

    expect(() => session.setBrowserLivePaused(true), throwsStateError);

    await session.close();
  });

  test('sends raw voice messages over a direct desktop session', () async {
    final transport = _SkillsTransport();
    final session = HelixSession(transport);

    await session.sendVoiceMessage('VOICE_SESSION_START', {
      'session_id': 'mobile_voice_session_1',
      'mode': 'live',
      'server_audio': false,
    });

    expect(transport.sent.single.type, 'VOICE_SESSION_START');
    expect(transport.sent.single.payload['server_audio'], isFalse);
    await session.close();
  });

  test('sends mobile conversation history and explicit shell-command intent',
      () async {
    final transport = _SkillsTransport();
    final session = HelixSession(transport);
    session.sourceDeviceId = 'abcdefghijklmnopqrstuvwxyz123456';

    await session.sendUserText(
      text: 'Execute command',
      conversationId: 'mobile-session',
      conversationHistory: const [
        {'role': 'user', 'content': 'Earlier question'},
        {'role': 'assistant', 'content': 'Earlier answer'},
      ],
      mobileShellCommand: true,
    );

    expect(transport.sent.single.type, 'USER_TEXT');
    expect(transport.sent.single.payload['conversation_id'],
        'mobile_abcdefghijklmnopqrstuvwxyz123456');
    expect(transport.sent.single.payload['conversation_history'], [
      {'role': 'user', 'content': 'Earlier question'},
      {'role': 'assistant', 'content': 'Earlier answer'},
    ]);
    expect(transport.sent.single.payload['mobile_shell_command'], isTrue);
    await session.close();
  });

  test('answers question cards with the event bus request contract', () async {
    final transport = _SkillsTransport();
    final session = HelixSession(transport);

    await session.answerQuestion(
      requestId: '7d1c9a50-cc15-4f4a-9ddb-0afc61fd9b83',
      key: 'b',
      text: 'Option B',
    );

    expect(transport.sent.single.type, 'USER_QUESTION_ANSWER');
    expect(transport.sent.single.payload, {
      'request_id': '7d1c9a50-cc15-4f4a-9ddb-0afc61fd9b83',
      'key': 'b',
      'text': 'Option B',
      'answered_by': 'mobile',
    });
    await session.close();
  });

  test('wraps voice messages in the relay envelope', () async {
    final transport = _SkillsTransport();
    final session = HelixSession(transport, relaySkillsRequests: true);

    await session.sendVoiceMessage('VOICE_AUDIO_CHUNK', {
      'session_id': 'mobile_voice_session_1',
      'audio_base64': 'AAAAAA==',
      'sample_rate': 16000,
      'channels': 1,
    });

    expect(transport.sent.single.type, 'VOICE_MESSAGE');
    expect(transport.sent.single.payload['voice_type'], 'VOICE_AUDIO_CHUNK');
    expect(transport.sent.single.payload['voice_payload'], {
      'session_id': 'mobile_voice_session_1',
      'audio_base64': 'AAAAAA==',
      'sample_rate': 16000,
      'channels': 1,
    });
    await session.close();
  });

  test('rejects arbitrary messages through the voice helper', () async {
    final transport = _SkillsTransport();
    final session = HelixSession(transport);

    expect(
      () => session.sendVoiceMessage('USER_TEXT', {'text': 'not voice'}),
      throwsArgumentError,
    );
    expect(transport.sent, isEmpty);
    await session.close();
  });

  test('uses the relay device id announced on an authenticated reconnect',
      () async {
    final transport = _SkillsTransport();
    final session = HelixSession(transport, relaySkillsRequests: true);

    transport.respond(const HelixMessage(
      type: 'HELIX_DEVICE_READY',
      payload: {'device_id': 'abcdefghijklmnopqrstuvwxyz123456'},
    ));

    expect(session.sourceDeviceId, 'abcdefghijklmnopqrstuvwxyz123456');
    await session.close();
  });
}

class _SkillsTransport implements HelixTransport {
  final _messages = StreamController<HelixMessage>.broadcast(sync: true);
  final sent = <HelixMessage>[];

  @override
  Stream<HelixMessage> get messages => _messages.stream;

  @override
  Stream<TransportState> get states => const Stream.empty();

  @override
  Future<void> connect() async {}

  @override
  Future<void> send(HelixMessage message) async {
    sent.add(message);
    if (message.type == 'GET_SKILLS') {
      _messages.add(HelixMessage(
        type: 'GET_SKILLS',
        requestId: message.requestId,
        payload: {
          'skills': [
            {'name': 'research', 'description': 'Research a topic.'},
          ],
        },
      ));
    } else if (message.type == 'GET_MODELS') {
      _messages.add(HelixMessage(
        type: message.type,
        requestId: message.requestId,
        payload: {
          'items': [
            {
              'id': 'copilot-auto',
              'provider': 'copilot',
              'display_name': 'Copilot Auto',
            },
          ],
        },
      ));
    } else if (message.type == 'SAVE_SETTINGS') {
      _messages.add(HelixMessage(
        type: message.type,
        requestId: message.requestId,
        payload: {'saved': true},
      ));
    } else if (message.type == 'GET_SUBAGENT_PROFILES') {
      _messages.add(HelixMessage(
        type: message.type,
        requestId: message.requestId,
        payload: {'items': <Map<String, dynamic>>[]},
      ));
    }
  }

  void respond(HelixMessage message) => _messages.add(message);

  @override
  Future<void> close() => _messages.close();
}
