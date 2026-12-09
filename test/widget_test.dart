import 'package:flutter_test/flutter_test.dart';
import 'package:autocheck/main.dart';

void main() {
  testWidgets('AutoCheck opens the sign-in screen without a saved session', (tester) async {
    await tester.pumpWidget(const AutoCheckApp());
    await tester.pumpAndSettle();

    expect(find.text('AutoCheck'), findsOneWidget);
    expect(find.text('Войдите в свой аккаунт'), findsOneWidget);
    expect(find.text('Войти'), findsOneWidget);
  });
}
