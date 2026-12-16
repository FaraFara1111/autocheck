import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:autocheck/main.dart';

void main() {
  testWidgets('shows the AutoCheck sign-in form', (WidgetTester tester) async {
    await tester.pumpWidget(
      const MaterialApp(
        home: AuthScreen(
          onAuthenticated: _noop,
          onRetry: _noop,
        ),
      ),
    );

    expect(find.text('AutoCheck'), findsOneWidget);
    expect(find.text('Войдите в свой аккаунт'), findsOneWidget);
    expect(find.byType(TextField), findsNWidgets(2));
    expect(find.text('Войти'), findsOneWidget);
  });
}

void _noop() {}
