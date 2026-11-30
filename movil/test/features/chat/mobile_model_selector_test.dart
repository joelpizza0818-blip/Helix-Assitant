import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:helix_mobile/features/chat/mobile_model_selector.dart';

void main() {
  testWidgets('shows and selects available keyless Desktop models',
      (tester) async {
    MobileModelInfo? selected;
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: Builder(
          builder: (context) => ElevatedButton(
            onPressed: () async {
              selected = await showMobileModelSelector(
                context,
                currentModelId: 'other-model',
                keylessOnly: true,
                keylessModels: const [
                  MobileModelInfo(
                    id: 'copilot-auto',
                    name: 'Copilot Auto',
                    description: 'GitHub Copilot · sesión sin API key',
                    provider: 'copilot',
                    tier: ModelTier.keyless,
                    badge: 'GitHub Copilot',
                  ),
                ],
              );
            },
            child: const Text('Open selector'),
          ),
        ),
      ),
    ));

    await tester.tap(find.text('Open selector'));
    await tester.pumpAndSettle();

    expect(find.text('Proveedores sin API key (Desktop)'), findsOneWidget);
    expect(find.text('Open Weight Cloud (0-Cost · OpenRouter)'), findsNothing);
    await tester.tap(find.text('Copilot Auto'));
    await tester.pumpAndSettle();

    expect(selected?.id, 'copilot-auto');
    expect(selected?.provider, 'copilot');
  });
}
