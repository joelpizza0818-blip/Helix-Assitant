import 'dart:convert';
import 'dart:async';

import 'package:web_socket_channel/web_socket_channel.dart';

import 'websocket_channel_factory.dart';

import '../models/protocol_message.dart';
import 'helix_transport.dart';

class WebSocketHelixTransport implements HelixTransport {
  WebSocketHelixTransport({
    required this.uri,
    required this.token,
    this.onDiagnostic,
    int maxReconnectAttempts = _defaultMaxReconnectAttempts,
  })  : _maxReconnectAttempts = maxReconnectAttempts,
        assert(maxReconnectAttempts > 0) {
    if (maxReconnectAttempts < 1) {
      throw ArgumentError.value(
        maxReconnectAttempts,
        'maxReconnectAttempts',
        'Must be greater than zero.',
      );
    }
  }

  final Uri uri;
  final String token;
  final void Function(String message)? onDiagnostic;
  final int _maxReconnectAttempts;
  final _messages = StreamController<HelixMessage>.broadcast();
  final _states = StreamController<TransportState>.broadcast();
  WebSocketChannel? _channel;
  Timer? _reconnectTimer;
  bool _closed = false;
  int _reconnectAttempt = 0;
  static const _defaultMaxReconnectAttempts = 8;
  static const _stableConnectionWindow = Duration(seconds: 30);

  @override
  Stream<HelixMessage> get messages => _messages.stream;

  @override
  Stream<TransportState> get states => _states.stream;

  void _diagnose(String message) => onDiagnostic?.call(message);

  String _safeEndpoint() =>
      '${uri.scheme}://${uri.host}${uri.hasPort ? ':${uri.port}' : ''}';

  String _safeError(Object error) {
    final message = error
        .toString()
        .replaceAll(
          RegExp(r'Bearer\s+\S+', caseSensitive: false),
          'Bearer [redacted]',
        )
        .replaceAll(
          RegExp(r'\b(?:https?|wss?)://\S+', caseSensitive: false),
          '[url]',
        )
        .replaceAll(RegExp(r'\b[A-Za-z0-9_-]{20,}\b'), '[redacted]')
        .replaceAll(RegExp(r'[\r\n]+'), ' ')
        .trim();
    return message.length > 180 ? '${message.substring(0, 180)}…' : message;
  }

  @override
  Future<void> connect() async {
    if (_closed) throw StateError('HELIX transport is closed');
    _reconnectAttempt = 0;
    _diagnose('connect requested endpoint=${_safeEndpoint()}');
    _states.add(TransportState.connecting);
    await _open();
  }

  Future<void> _open() async {
    if (_closed) return;
    final openStartedAt = DateTime.now();
    _diagnose('websocket upgrade started endpoint=${_safeEndpoint()}');
    final channel = connectAuthenticatedWebSocket(uri, token);
    _channel = channel;
    try {
      await channel.ready.timeout(
        const Duration(seconds: 12),
        onTimeout: () => throw TimeoutException(
          'HELIX relay did not respond within 12 seconds',
        ),
      );
    } on Object catch (error) {
      _diagnose(
        'websocket upgrade failed type=${error.runtimeType} '
        'detail=${_safeError(error)}',
      );
      if (identical(_channel, channel)) _channel = null;
      await channel.sink.close();
      rethrow;
    }
    if (_closed) {
      await channel.sink.close();
      return;
    }
    final connectedAt = DateTime.now();
    _diagnose(
      'websocket upgrade complete elapsedMs='
      '${connectedAt.difference(openStartedAt).inMilliseconds}',
    );
    _states.add(TransportState.connected);
    var receivedFirstMessage = false;
    channel.stream.listen(
      (value) {
        try {
          final text = value is String
              ? value
              : (value is List<int> ? utf8.decode(value) : value.toString());
          final message = HelixMessage.fromJson(text);
          if (!receivedFirstMessage) {
            receivedFirstMessage = true;
            _diagnose('first server message type=${message.type}');
          }
          if (message.type == 'HELIX_DEVICE_READY') {
            _diagnose('relay confirmed mobile device identity');
          }
          _messages.add(message);
        } on Object catch (error, stackTrace) {
          _diagnose(
            'server message parse failed type=${error.runtimeType} '
            'detail=${_safeError(error)}',
          );
          _messages.addError(error, stackTrace);
        }
      },
      onError: (Object error, StackTrace stackTrace) {
        _diagnose(
          'websocket stream error type=${error.runtimeType} '
          'detail=${_safeError(error)}',
        );
        _messages.addError(error, stackTrace);
        _scheduleReconnect(connectedAt: connectedAt);
      },
      onDone: () {
        final duration = DateTime.now().difference(connectedAt);
        _diagnose(
          'websocket closed code=${channel.closeCode ?? 'none'} '
          'reason=${_safeError(channel.closeReason ?? 'none')} '
          'uptimeMs=${duration.inMilliseconds}',
        );
        if (identical(_channel, channel)) _channel = null;
        if (!_closed) _scheduleReconnect(connectedAt: connectedAt);
      },
    );
  }

  void _scheduleReconnect({DateTime? connectedAt}) {
    if (_closed || _reconnectTimer != null) return;
    final uptime =
        connectedAt == null ? null : DateTime.now().difference(connectedAt);
    if (uptime != null && uptime >= _stableConnectionWindow) {
      _reconnectAttempt = 0;
    }
    if (_reconnectAttempt >= _maxReconnectAttempts) {
      _diagnose('reconnect limit reached attempts=$_reconnectAttempt');
      _states.add(TransportState.disconnected);
      return;
    }
    final exponent = _reconnectAttempt.clamp(0, 5);
    final delay = Duration(seconds: 1 << exponent);
    _diagnose(
      'reconnect scheduled attempt=${_reconnectAttempt + 1}/'
      '$_maxReconnectAttempts delaySeconds=${delay.inSeconds} '
      'uptimeMs=${uptime?.inMilliseconds ?? 'unknown'}',
    );
    _reconnectAttempt++;
    _states.add(TransportState.reconnecting);
    _reconnectTimer = Timer(delay, () {
      _reconnectTimer = null;
      unawaited(_retryConnect());
    });
  }

  Future<void> _retryConnect() async {
    if (_closed) return;
    try {
      await _open();
    } on Object catch (error, stackTrace) {
      if (_closed) return;
      _diagnose(
        'reconnect attempt failed type=${error.runtimeType} '
        'detail=${_safeError(error)}',
      );
      _messages.addError(error, stackTrace);
      _scheduleReconnect();
    }
  }

  @override
  Future<void> send(HelixMessage message) async {
    final channel = _channel;
    if (_closed || channel == null) {
      throw StateError('HELIX transport is not connected');
    }
    channel.sink.add(message.toJson());
  }

  @override
  Future<void> close() async {
    if (_closed) return;
    _closed = true;
    _reconnectTimer?.cancel();
    _reconnectTimer = null;
    _states.add(TransportState.disconnected);
    await _channel?.sink.close();
    _channel = null;
    await _messages.close();
    await _states.close();
  }
}
