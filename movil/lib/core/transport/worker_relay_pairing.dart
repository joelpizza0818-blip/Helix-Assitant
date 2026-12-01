import 'dart:async';
import 'dart:convert';

import 'websocket_channel_factory.dart';

class WorkerRelayPairingClient {
  WorkerRelayPairingClient({
    required this.uri,
    required this.invitationToken,
    this.onDiagnostic,
  });

  final Uri uri;
  final String invitationToken;
  final void Function(String message)? onDiagnostic;

  void _diagnose(String message) => onDiagnostic?.call(message);

  String _safeCloseReason(String? reason) {
    if (reason == null || reason.isEmpty) return 'none';
    final safeReason = reason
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
    return safeReason.length > 120
        ? '${safeReason.substring(0, 120)}…'
        : safeReason;
  }

  Future<WorkerRelayCredentials> pair() async {
    _diagnose('relay pairing started');
    final channel = connectAuthenticatedWebSocket(uri, invitationToken);
    StreamSubscription<dynamic>? subscription;
    try {
      try {
        await channel.ready.timeout(
          const Duration(seconds: 12),
          onTimeout: () => throw TimeoutException(
              'HELIX relay did not respond within 12 seconds'),
        );
        _diagnose('relay pairing websocket upgrade complete');
      } on Object catch (error) {
        _diagnose('relay pairing upgrade failed type=${error.runtimeType}');
        rethrow;
      }
      final result = Completer<WorkerRelayCredentials>();
      subscription = channel.stream.listen(
        (value) {
          if (value is! String) {
            if (!result.isCompleted) {
              result.completeError(const FormatException(
                  'Relay pairing response must be text.'));
            }
            return;
          }
          try {
            final decoded = jsonDecode(value);
            if (decoded is! Map<String, dynamic> ||
                decoded['type'] is! String) {
              _diagnose('relay pairing received invalid message');
              throw const FormatException('Relay pairing response is invalid.');
            }
            // Pending is a normal wait state; keep listening until the desktop makes the decision.
            if (decoded['type'] == 'HELIX_PAIRING_PENDING') {
              _diagnose('relay pairing message phase=pending');
              return;
            }
            if (decoded['type'] == 'HELIX_PAIRING_REJECTED') {
              _diagnose('relay pairing message phase=rejected');
              throw StateError('The Desktop rejected this pairing request.');
            }
            if (decoded['type'] != 'HELIX_PAIRING_APPROVED') {
              _diagnose('relay pairing received unexpected message type');
              throw const FormatException('Unexpected relay pairing response.');
            }
            _diagnose('relay pairing message phase=approved');
            final payload = decoded['payload'];
            if (payload is! Map<String, dynamic>) {
              throw const FormatException(
                  'Relay pairing credentials are invalid.');
            }
            final deviceId = payload['device_id'];
            final deviceToken = payload['device_token'];
            // Approval is not a substitute for validating credentials before handing them to the session.
            if (deviceId is! String ||
                !RegExp(r'^[A-Za-z0-9_-]{20,64}$').hasMatch(deviceId) ||
                deviceToken is! String ||
                !RegExp(r'^[A-Za-z0-9_-]{40,128}$').hasMatch(deviceToken)) {
              throw const FormatException(
                  'Relay pairing credentials are invalid.');
            }
            if (!result.isCompleted) {
              result.complete(WorkerRelayCredentials(
                deviceId: deviceId,
                deviceToken: deviceToken,
              ));
            }
          } on Object catch (error, stackTrace) {
            if (!result.isCompleted) result.completeError(error, stackTrace);
          }
        },
        onError: (Object error, StackTrace stackTrace) {
          _diagnose('relay pairing stream error type=${error.runtimeType}');
          if (!result.isCompleted) result.completeError(error, stackTrace);
        },
        onDone: () {
          _diagnose(
            'relay pairing socket closed code=${channel.closeCode ?? 'none'} '
            'reason=${_safeCloseReason(channel.closeReason)}',
          );
          if (!result.isCompleted) {
            result.completeError(
                StateError('The pairing connection closed before approval.'));
          }
        },
        cancelOnError: true,
      );
      try {
        final credentials = await result.future.timeout(
          const Duration(minutes: 5),
          onTimeout: () => throw TimeoutException(
              'Desktop approval timed out after five minutes.'),
        );
        _diagnose('relay pairing approved; device credentials received');
        return credentials;
      } on Object catch (error) {
        _diagnose('relay pairing ended type=${error.runtimeType}');
        rethrow;
      }
    } finally {
      await subscription?.cancel();
      await channel.sink.close();
    }
  }
}

class WorkerRelayCredentials {
  const WorkerRelayCredentials({
    required this.deviceId,
    required this.deviceToken,
  });

  final String deviceId;
  final String deviceToken;
}
