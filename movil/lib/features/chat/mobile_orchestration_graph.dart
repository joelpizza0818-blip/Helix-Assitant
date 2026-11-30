import 'dart:async';

import 'package:flutter/material.dart';

import '../../core/models/protocol_message.dart';
import '../../core/session/helix_session.dart';

class OrchestrationNodeState {
  OrchestrationNodeState({
    required this.id,
    required this.label,
    required this.role,
    required this.status,
    this.parentId = 'orchestrator',
  });

  final String id;
  String label;
  String role;
  String status;
  String parentId;
}

class MobileOrchestrationGraph extends StatefulWidget {
  const MobileOrchestrationGraph({
    super.key,
    required this.session,
    this.initialStatuses = const [],
  });

  final HelixSession? session;
  final List<Map<String, dynamic>> initialStatuses;

  @override
  State<MobileOrchestrationGraph> createState() =>
      _MobileOrchestrationGraphState();
}

class _MobileOrchestrationGraphState extends State<MobileOrchestrationGraph>
    with SingleTickerProviderStateMixin {
  final Map<String, OrchestrationNodeState> _nodes = {};
  StreamSubscription<HelixMessage>? _sub;
  late final AnimationController _pulse;

  @override
  void initState() {
    super.initState();
    _pulse = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 1400),
    )..repeat(reverse: true);
    _seedInitial();
    _subscribe();
  }

  @override
  void didUpdateWidget(covariant MobileOrchestrationGraph oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.session != widget.session) {
      _sub?.cancel();
      _nodes.clear();
      _seedInitial();
      _subscribe();
    } else if (oldWidget.initialStatuses != widget.initialStatuses) {
      _seedInitial();
    }
  }

  @override
  void dispose() {
    _sub?.cancel();
    _pulse.dispose();
    super.dispose();
  }

  void _seedInitial() {
    for (final item in widget.initialStatuses) {
      final id = (item['agent_id'] ?? item['profile_id'] ?? '').toString();
      if (id.isEmpty) continue;
      _nodes[id] = OrchestrationNodeState(
        id: id,
        label: (item['name'] ?? item['profile_id'] ?? id).toString(),
        role: (item['role'] ?? 'subagent').toString(),
        status: (item['status'] ?? 'idle').toString().toLowerCase(),
        parentId: (item['parent_id'] ?? 'orchestrator').toString(),
      );
    }
  }

  void _subscribe() {
    final session = widget.session;
    if (session == null) return;
    _sub = session.events.listen((msg) {
      if (msg.type != 'agent_update' && msg.type != 'AGENT_UPDATE') return;
      final payload = msg.payload;
      final ev = (payload['event_type'] ?? '').toString();
      final id = (payload['agent_id'] ?? payload['id'] ?? '').toString();
      if (id.isEmpty) return;

      final label = (payload['name'] ?? payload['profile_id'] ?? id).toString();
      final role = (payload['role'] ?? 'subagent').toString();
      final parentId = (payload['parent_id'] ?? 'orchestrator').toString();
      final rawStatus = (payload['status'] ?? '').toString().toLowerCase();

      String status = rawStatus;
      if (ev == 'SUBAGENT_SPAWNED' || ev == 'AGENT_STARTED') {
        status = 'running';
      } else if (ev == 'AGENT_COMPLETED' || ev == 'SUBAGENT_COMPLETED') {
        status = 'completed';
      } else if (ev == 'AGENT_FAILED' || ev == 'SUBAGENT_FAILED') {
        status = 'failed';
      } else if (ev == 'AGENT_CANCELLED') {
        status = 'cancelled';
      }
      if (status.isEmpty) status = 'running';

      if (!mounted) return;
      setState(() {
        final existing = _nodes[id];
        if (existing == null) {
          _nodes[id] = OrchestrationNodeState(
            id: id,
            label: label,
            role: role,
            status: status,
            parentId: parentId,
          );
        } else {
          existing.label = label;
          existing.role = role;
          existing.status = status;
        }
      });
    });
  }

  Color _statusColor(String status) {
    switch (status) {
      case 'running':
        return const Color(0xFFEE6018);
      case 'completed':
        return const Color(0xFF4ADE80);
      case 'failed':
      case 'cancelled':
        return const Color(0xFFF87171);
      default:
        return const Color(0xFF6B7280);
    }
  }

  @override
  Widget build(BuildContext context) {
    final nodes = _nodes.values.toList(growable: false);
    final runningCount = nodes.where((n) => n.status == 'running').length;

    return Container(
      margin: const EdgeInsets.only(bottom: 16),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: const Color(0xFF141519),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(
          color: runningCount > 0
              ? const Color(0x66EE6018)
              : const Color(0xFF262830),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Icon(
                Icons.hub_outlined,
                size: 18,
                color: runningCount > 0
                    ? const Color(0xFFEE6018)
                    : const Color(0xFF9CA3AF),
              ),
              const SizedBox(width: 8),
              const Expanded(
                child: Text(
                  'Grafo de orquestación',
                  style: TextStyle(fontWeight: FontWeight.w700, fontSize: 15),
                ),
              ),
              Container(
                padding:
                    const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                decoration: BoxDecoration(
                  color: runningCount > 0
                      ? const Color(0x26EE6018)
                      : const Color(0xFF1F2128),
                  borderRadius: BorderRadius.circular(999),
                ),
                child: Text(
                  runningCount > 0
                      ? '$runningCount activo${runningCount > 1 ? 's' : ''}'
                      : '${nodes.length} nodo${nodes.length == 1 ? '' : 's'}',
                  style: TextStyle(
                    fontSize: 11,
                    fontWeight: FontWeight.w600,
                    color: runningCount > 0
                        ? const Color(0xFFFF8F52)
                        : const Color(0xFF9CA3AF),
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          // Root orchestrator node
          Center(
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
              decoration: BoxDecoration(
                color: const Color(0xFF1E2028),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: const Color(0xFFEE6018)),
              ),
              child: const Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(Icons.auto_awesome, size: 15, color: Color(0xFFEE6018)),
                  SizedBox(width: 6),
                  Text(
                    'HELIX Orquestador',
                    style: TextStyle(fontWeight: FontWeight.w700, fontSize: 12.5),
                  ),
                ],
              ),
            ),
          ),
          if (nodes.isEmpty)
            const Padding(
              padding: EdgeInsets.only(top: 12, bottom: 4),
              child: Text(
                'Sin subagentes activos ahora. Se mostrará en vivo al iniciar una orquestación.',
                textAlign: TextAlign.center,
                style: TextStyle(color: Color(0xFF7B8088), fontSize: 12),
              ),
            )
          else ...[
            SizedBox(
              height: 26,
              child: AnimatedBuilder(
                animation: _pulse,
                builder: (_, __) => CustomPaint(
                  painter: _GraphEdgePainter(
                    count: nodes.length,
                    activeColor: runningCount > 0
                        ? Color.lerp(const Color(0x55EE6018),
                            const Color(0xFFEE6018), _pulse.value)!
                        : const Color(0xFF343844),
                  ),
                ),
              ),
            ),
            Wrap(
              alignment: WrapAlignment.center,
              spacing: 8,
              runSpacing: 8,
              children: [
                for (final node in nodes)
                  Container(
                    constraints: const BoxConstraints(minWidth: 110, maxWidth: 165),
                    padding: const EdgeInsets.symmetric(
                        horizontal: 10, vertical: 8),
                    decoration: BoxDecoration(
                      color: const Color(0xFF1A1C23),
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(
                        color: _statusColor(node.status).withValues(alpha: 0.7),
                      ),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Container(
                              width: 7,
                              height: 7,
                              decoration: BoxDecoration(
                                shape: BoxShape.circle,
                                color: _statusColor(node.status),
                              ),
                            ),
                            const SizedBox(width: 6),
                            Flexible(
                              child: Text(
                                node.label,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontWeight: FontWeight.w700,
                                  fontSize: 12,
                                ),
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 2),
                        Text(
                          '${node.role} · ${node.status}',
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            color: Color(0xFF9CA3AF),
                            fontSize: 10.5,
                          ),
                        ),
                      ],
                    ),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

class _GraphEdgePainter extends CustomPainter {
  _GraphEdgePainter({required this.count, required this.activeColor});

  final int count;
  final Color activeColor;

  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()
      ..color = activeColor
      ..strokeWidth = 1.6
      ..style = PaintingStyle.stroke;
    final top = Offset(size.width / 2, 0);
    final midY = size.height * 0.5;
    final clamped = count.clamp(1, 5);
    for (var i = 0; i < clamped; i++) {
      final frac = clamped == 1 ? 0.5 : (i + 0.5) / clamped;
      final bottom = Offset(size.width * frac, size.height);
      final path = Path()
        ..moveTo(top.dx, top.dy)
        ..cubicTo(top.dx, midY, bottom.dx, midY, bottom.dx, bottom.dy);
      canvas.drawPath(path, paint);
    }
  }

  @override
  bool shouldRepaint(covariant _GraphEdgePainter oldDelegate) =>
      oldDelegate.count != count || oldDelegate.activeColor != activeColor;
}
