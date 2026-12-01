import 'dart:math';

import '../config/mobile_config.dart';
import '../transport/ssh_tunnel.dart';
import '../transport/websocket_transport.dart';
import '../transport/worker_relay_pairing.dart';
import 'helix_session.dart';

enum MobileConnectionStage {
  preparing,
  openingTunnel,
  waitingForApproval,
  connecting,
  reconnecting,
  connected,
  failed,
}

/// Owns the native transport chain used by the mobile app. A relay connects
/// directly over WSS; SSH mode first binds a loopback forward and then speaks
/// the same authenticated HELIX WebSocket protocol through it.
class MobileConnection {
  MobileConnection({SshTunnelManager? ssh})
      : _ssh = ssh ?? SshTunnelManagerImpl();

  final SshTunnelManager _ssh;
  static const _deviceIdCharacters =
      'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-';
  String _sourceDeviceId = _createSourceDeviceId();
  HelixSession? session;
  String? authenticatedToken;
  String? _transportMode;
  MobileConnectionStage _stage = MobileConnectionStage.preparing;
  final List<String> _diagnosticEntries = [];
  String get sourceDeviceId => _sourceDeviceId;
  MobileConnectionStage get stage => _stage;
  List<String> get diagnostics => List.unmodifiable(_diagnosticEntries);

  String get diagnosticReport => [
        'HELIX mobile connection diagnostics',
        'transport=${_transportMode ?? 'unknown'}',
        ..._diagnosticEntries,
      ].join('\n');

  void _recordDiagnostic(String message) {
    final safeMessage = message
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
    final timestamp = DateTime.now().toUtc().toIso8601String();
    _diagnosticEntries.add('[$timestamp] $safeMessage');
    if (_diagnosticEntries.length > 100) {
      _diagnosticEntries.removeRange(0, _diagnosticEntries.length - 100);
    }
  }

  static String _createSourceDeviceId() {
    final random = Random.secure();
    return List.generate(
      32,
      (_) => _deviceIdCharacters[random.nextInt(_deviceIdCharacters.length)],
    ).join();
  }

  Future<HelixSession> connect(
    MobileConfig config,
    String token, {
    String? savedDeviceId,
    void Function(MobileConnectionStage stage)? onProgress,
  }) async {
    _transportMode = config.mode.name;
    _updateStage(MobileConnectionStage.preparing, onProgress);
    _recordDiagnostic(
      'connect requested pairing=${config.requiresDeviceApproval} '
      'savedDevice=${savedDeviceId != null}',
    );
    try {
      return await _connect(
        config,
        token,
        savedDeviceId: savedDeviceId,
        onProgress: onProgress,
      );
    } on Object catch (error) {
      _updateStage(MobileConnectionStage.failed, onProgress);
      _recordDiagnostic(
        'connection setup failed type=${error.runtimeType}',
      );
      rethrow;
    }
  }

  Future<HelixSession> _connect(
    MobileConfig config,
    String token, {
    String? savedDeviceId,
    void Function(MobileConnectionStage stage)? onProgress,
  }) async {
    final invitationExpiresAt = config.invitationExpiresAt;
    if (invitationExpiresAt != null &&
        !invitationExpiresAt.isAfter(DateTime.now())) {
      _recordDiagnostic('pairing invitation expired before connect');
      throw StateError('The HELIX pairing invitation has expired.');
    }
    await close();
    if (savedDeviceId != null) _sourceDeviceId = savedDeviceId;
    Uri uri;
    var sessionToken = token;
    if (config.mode == MobileTransportMode.sshTunnel) {
      _updateStage(MobileConnectionStage.openingTunnel, onProgress);
      _recordDiagnostic('ssh tunnel opening');
      final localPort = await _ssh.open(config.desktop, localPort: 0);
      uri = Uri(scheme: 'ws', host: '127.0.0.1', port: localPort);
      _recordDiagnostic('ssh tunnel ready localPort=$localPort');
    } else {
      final relay = config.relayWssUrl;
      if (relay == null || relay.isEmpty) {
        _recordDiagnostic('relay URL is missing');
        throw StateError('A relay WSS URL is required.');
      }
      uri = Uri.parse(relay);
      _recordDiagnostic(
        'relay endpoint selected scheme=${uri.scheme} host=${uri.host} '
        'port=${uri.hasPort ? uri.port : 'default'}',
      );
      if (config.requiresDeviceApproval) {
        _updateStage(MobileConnectionStage.waitingForApproval, onProgress);
        final credentials = await WorkerRelayPairingClient(
          uri: uri,
          invitationToken: token,
          onDiagnostic: _recordDiagnostic,
        ).pair();
        sessionToken = credentials.deviceToken;
        _sourceDeviceId = credentials.deviceId;
        _recordDiagnostic('pairing credentials accepted by client');
        // Wait a brief moment to allow the pairing WebSocket close handshake to finalize on the relay
        await Future<void>.delayed(const Duration(milliseconds: 200));
      }
    }
    _updateStage(MobileConnectionStage.connecting, onProgress);
    final transport = WebSocketHelixTransport(
      uri: uri,
      token: sessionToken,
      onDiagnostic: _recordDiagnostic,
    );
    final nextSession = HelixSession(
      transport,
      requestTimeout: config.requestTimeout,
      sourceDeviceId: _sourceDeviceId,
      relaySkillsRequests: config.mode == MobileTransportMode.relay,
    );
    session = nextSession;
    await nextSession.connect();
    _updateStage(MobileConnectionStage.connected, onProgress);
    _recordDiagnostic('transport connected; server identity not yet confirmed');
    authenticatedToken = sessionToken;
    return nextSession;
  }

  void _updateStage(
    MobileConnectionStage stage,
    void Function(MobileConnectionStage stage)? onProgress,
  ) {
    _stage = stage;
    onProgress?.call(stage);
  }

  Future<void> close() async {
    await session?.close();
    session = null;
    authenticatedToken = null;
    await _ssh.close();
  }
}
