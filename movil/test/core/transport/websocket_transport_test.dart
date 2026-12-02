import 'dart:async';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:helix_mobile/core/transport/helix_transport.dart';
import 'package:helix_mobile/core/transport/websocket_transport.dart';

void main() {
  test('keeps legacy relays alive without client-generated heartbeat frames',
      () async {
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    final serverSocket = Completer<WebSocket>();
    final applicationMessages = <dynamic>[];
    final serverSubscription = server.listen((request) async {
      final socket = await WebSocketTransformer.upgrade(request);
      serverSocket.complete(socket);
      socket.listen((value) {
        applicationMessages.add(value);
        socket.close(4403, 'Unexpected application heartbeat');
      });
      socket.add('{"type":"agent_message","payload":{"text":"ready"}}');
    });
    final transport = WebSocketHelixTransport(
      uri: Uri(
        scheme: 'ws',
        host: InternetAddress.loopbackIPv4.address,
        port: server.port,
      ),
      token: 'test-token-with-more-than-forty-characters-123456',
    );
    final messages = <String>[];
    final messageSubscription =
        transport.messages.listen((message) => messages.add(message.type));

    try {
      await transport.connect();
      final socket = await serverSocket.future;
      await Future<void>.delayed(const Duration(seconds: 21));
      expect(messages, ['agent_message']);
      expect(applicationMessages, isEmpty);
      expect(socket.readyState, WebSocket.open);
    } finally {
      await transport.close();
      await messageSubscription.cancel();
      await serverSubscription.cancel();
      await server.close(force: true);
    }
  });

  test('stops reconnecting after repeated short-lived WebSocket sessions',
      () async {
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    var connectionCount = 0;
    final serverSubscription = server.listen((request) async {
      connectionCount++;
      final socket = await WebSocketTransformer.upgrade(request);
      await Future<void>.delayed(const Duration(milliseconds: 10));
      await socket.close();
    });
    final transport = WebSocketHelixTransport(
      uri: Uri(
        scheme: 'ws',
        host: InternetAddress.loopbackIPv4.address,
        port: server.port,
      ),
      token: 'test-token-with-more-than-forty-characters-123456',
      maxReconnectAttempts: 1,
    );
    final states = <TransportState>[];
    final disconnected = Completer<void>();
    final stateSubscription = transport.states.listen((state) {
      states.add(state);
      if (state == TransportState.disconnected &&
          states.contains(TransportState.reconnecting) &&
          !disconnected.isCompleted) {
        disconnected.complete();
      }
    });

    try {
      await transport.connect();
      await disconnected.future.timeout(const Duration(seconds: 5));

      expect(connectionCount, 2);
      expect(states, contains(TransportState.reconnecting));
      expect(states.last, TransportState.disconnected);
    } finally {
      await transport.close();
      await stateSubscription.cancel();
      await serverSubscription.cancel();
      await server.close(force: true);
    }
  });

  test('diagnostics retain close code while redacting token-like reasons',
      () async {
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    const secret = 'abcdefghijklmnopqrstuvwxyz1234567890ABCD';
    final serverSubscription = server.listen((request) async {
      final socket = await WebSocketTransformer.upgrade(request);
      await socket.close(4403, 'Rejected $secret');
    });
    final diagnostics = <String>[];
    final transport = WebSocketHelixTransport(
      uri: Uri(
        scheme: 'ws',
        host: InternetAddress.loopbackIPv4.address,
        port: server.port,
      ),
      token: 'test-token-with-more-than-forty-characters-123456',
      maxReconnectAttempts: 1,
      onDiagnostic: diagnostics.add,
    );
    final disconnected = Completer<void>();
    final stateSubscription = transport.states.listen((state) {
      if (state == TransportState.disconnected &&
          diagnostics.any((entry) => entry.contains('websocket closed')) &&
          !disconnected.isCompleted) {
        disconnected.complete();
      }
    });

    try {
      await transport.connect();
      await disconnected.future.timeout(const Duration(seconds: 5));

      expect(diagnostics.join('\n'), contains('code=4403'));
      expect(diagnostics.join('\n'), contains('reason=Rejected [redacted]'));
      expect(diagnostics.join('\n'), isNot(contains(secret)));
    } finally {
      await transport.close();
      await stateSubscription.cancel();
      await serverSubscription.cancel();
      await server.close(force: true);
    }
  });
}
