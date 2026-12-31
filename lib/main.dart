import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:url_launcher/url_launcher.dart';
import 'services/auth_api.dart';
import 'services/autocheck_api.dart';
import 'screens/short_report_screen.dart';
import 'screens/sale_contract_screen.dart';
import 'screens/vehicle_history_screen.dart';
import 'screens/inspection_checklist_screen.dart';
import 'screens/admin_screen.dart';
import 'services/vehicle_store.dart';
import 'services/report_pdf.dart';
import 'widgets/full_report_action.dart';


void main() {
  runApp(const AutoCheckApp());
}

class AutoCheckApp extends StatelessWidget {
  const AutoCheckApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      title: 'AutoCheck',
      theme: ThemeData(
        brightness: Brightness.dark,
        scaffoldBackgroundColor: const Color(0xFF101522),
        colorScheme: ColorScheme.fromSeed(
          seedColor: const Color(0xFF3478F6),
          brightness: Brightness.dark,
        ).copyWith(
          primary: const Color(0xFF3478F6),
          surface: const Color(0xFF202B3D),
        ),
        appBarTheme: const AppBarTheme(
          backgroundColor: Color(0xFF101522),
          foregroundColor: Colors.white,
          elevation: 0,
        ),
      ),
      home: const AuthGate(),
    );
  }
}


class AuthGate extends StatefulWidget {
  const AuthGate({super.key});

  @override
  State<AuthGate> createState() => _AuthGateState();
}

class _AuthGateState extends State<AuthGate> {
  bool _loading = true;
  bool _signedIn = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _restoreSession();
  }

  Future<void> _restoreSession() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    final token = await AuthApi.readToken();
    if (token == null || token.isEmpty) {
      if (mounted) setState(() {
        _signedIn = false;
        _loading = false;
      });
      return;
    }

    try {
      await AuthApi.me();
      if (mounted) setState(() {
        _signedIn = true;
        _loading = false;
      });
    } catch (error) {
      if (mounted) setState(() {
        _signedIn = false;
        _loading = false;
        _error = error.toString();
      });
    }
  }

  void _onSignedIn() {
    setState(() {
      _signedIn = true;
      _error = null;
    });
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) {
      return const Scaffold(
        body: Center(child: CircularProgressIndicator()),
      );
    }
    if (_signedIn) return const HomeScreen();
    return AuthScreen(
      initialError: _error,
      onAuthenticated: _onSignedIn,
      onRetry: _restoreSession,
    );
  }
}

class AuthScreen extends StatefulWidget {
  final VoidCallback onAuthenticated;
  final VoidCallback onRetry;
  final String? initialError;

  const AuthScreen({
    super.key,
    required this.onAuthenticated,
    required this.onRetry,
    this.initialError,
  });

  @override
  State<AuthScreen> createState() => _AuthScreenState();
}

class _AuthScreenState extends State<AuthScreen> {
  final _emailController = TextEditingController();
  final _passwordController = TextEditingController();
  bool _isLogin = true;
  bool _isBusy = false;
  bool _hidePassword = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _error = widget.initialError;
  }

  @override
  void dispose() {
    _emailController.dispose();
    _passwordController.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_isBusy) return;
    final email = _emailController.text.trim();
    final password = _passwordController.text;

    if (email.isEmpty || password.isEmpty) {
      setState(() => _error = 'Заполните почту и пароль');
      return;
    }
    if (!_isLogin && password.length < 10) {
      setState(() => _error = 'Пароль должен содержать минимум 10 символов');
      return;
    }

    setState(() {
      _isBusy = true;
      _error = null;
    });

    try {
      if (_isLogin) {
        await AuthApi.login(email: email, password: password);
      } else {
        await AuthApi.register(email: email, password: password);
      }
      if (mounted) widget.onAuthenticated();
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _isBusy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 420),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  const Icon(Icons.directions_car, size: 76, color: Colors.blue),
                  const SizedBox(height: 14),
                  const Text(
                    'AutoCheck',
                    textAlign: TextAlign.center,
                    style: TextStyle(fontSize: 30, fontWeight: FontWeight.bold),
                  ),
                  const SizedBox(height: 8),
                  Text(
                    _isLogin ? 'Войдите в свой аккаунт' : 'Создайте аккаунт',
                    textAlign: TextAlign.center,
                    style: const TextStyle(color: Colors.white70),
                  ),
                  const SizedBox(height: 30),
                  TextField(
                    controller: _emailController,
                    keyboardType: TextInputType.emailAddress,
                    autocorrect: false,
                    decoration: const InputDecoration(
                      labelText: 'Электронная почта',
                      prefixIcon: Icon(Icons.email_outlined),
                      border: OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: 16),
                  TextField(
                    controller: _passwordController,
                    obscureText: _hidePassword,
                    decoration: InputDecoration(
                      labelText: 'Пароль',
                      prefixIcon: const Icon(Icons.lock_outline),
                      border: const OutlineInputBorder(),
                      suffixIcon: IconButton(
                        onPressed: () => setState(() => _hidePassword = !_hidePassword),
                        icon: Icon(_hidePassword ? Icons.visibility : Icons.visibility_off),
                      ),
                    ),
                    onSubmitted: (_) => _submit(),
                  ),
                  if (!_isLogin) ...[
                    const SizedBox(height: 8),
                    const Text(
                      'Не менее 10 символов',
                      style: TextStyle(color: Colors.white60, fontSize: 12),
                    ),
                  ],
                  if (_error != null) ...[
                    const SizedBox(height: 14),
                    Text(_error!, style: const TextStyle(color: Colors.redAccent)),
                  ],
                  const SizedBox(height: 22),
                  SizedBox(
                    height: 52,
                    child: ElevatedButton(
                      onPressed: _isBusy ? null : _submit,
                      child: _isBusy
                          ? const SizedBox(
                              width: 22, height: 22,
                              child: CircularProgressIndicator(strokeWidth: 2),
                            )
                          : Text(_isLogin ? 'Войти' : 'Зарегистрироваться'),
                    ),
                  ),
                  TextButton(
                    onPressed: _isBusy
                        ? null
                        : () => setState(() {
                              _isLogin = !_isLogin;
                              _error = null;
                            }),
                    child: Text(
                      _isLogin
                          ? 'Ещё нет аккаунта? Зарегистрироваться'
                          : 'Уже есть аккаунт? Войти',
                    ),
                  ),
                  if (widget.initialError != null)
                    TextButton(
                      onPressed: widget.onRetry,
                      child: const Text('Повторить подключение'),
                    ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class AccountScreen extends StatefulWidget {
  const AccountScreen({super.key});

  @override
  State<AccountScreen> createState() => _AccountScreenState();
}

class _AccountScreenState extends State<AccountScreen> {
  Map<String, dynamic>? _account;
  List<Map<String, dynamic>> _ledger = [];
  final _promoController = TextEditingController();
  String? _error;
  String? _promoMessage;
  bool _loading = true;
  bool _loggingOut = false;
  bool _redeemingPromo = false;
  bool _startingPayment = false;

  @override
  void initState() {
    super.initState();
    _loadAccount();
  }

  @override
  void dispose() {
    _promoController.dispose();
    super.dispose();
  }

  Future<void> _loadAccount() async {
    try {
      final data = await AuthApi.me();
      final ledger = await AuthApi.walletHistory();
      if (mounted) setState(() {
        _account = data;
        _ledger = ledger;
        _error = null;
        _loading = false;
      });
    } catch (error) {
      if (mounted) setState(() {
        _error = error.toString();
        _loading = false;
      });
    }
  }

  Future<void> _redeemPromo() async {
    final code = _promoController.text.trim();
    if (code.isEmpty || _redeemingPromo) return;
    setState(() {
      _redeemingPromo = true;
      _promoMessage = null;
    });
    try {
      await AuthApi.redeemPromo(code);
      _promoController.clear();
      await _loadAccount();
      if (mounted) setState(() => _promoMessage = 'Промокод активирован. Проверки начислены.');
    } catch (error) {
      if (mounted) setState(() => _promoMessage = error.toString());
    } finally {
      if (mounted) setState(() => _redeemingPromo = false);
    }
  }

  Future<void> _startPayment() async {
    if (_startingPayment) return;
    setState(() => _startingPayment = true);
    try {
      final checkout = await AuthApi.createPaymentCheckout();
      final rawUrl = checkout['payment_url']?.toString() ?? '';
      final uri = Uri.tryParse(rawUrl);
      if (uri == null ||
          uri.scheme != 'https' ||
          uri.host != 'www.payanyway.ru' ||
          uri.path != '/assistant.htm') {
        throw const FormatException('Сервер вернул недопустимую ссылку оплаты');
      }
      final opened = await launchUrl(uri, mode: LaunchMode.externalApplication);
      if (!opened) {
        throw Exception('Не удалось открыть страницу оплаты');
      }
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text('Страница оплаты открыта. После оплаты обновите баланс.'),
          ),
        );
      }
    } catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Не удалось создать оплату: $error')),
        );
      }
    } finally {
      if (mounted) setState(() => _startingPayment = false);
    }
  }

  Future<void> _logout() async {
    setState(() => _loggingOut = true);
    try {
      await AuthApi.logout();
    } catch (_) {
      // The local token is cleared even if the server is temporarily unavailable.
    }
    if (mounted) {
      Navigator.of(context).pushAndRemoveUntil(
        MaterialPageRoute(builder: (_) => const AuthGate()),
        (route) => false,
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final balance = _account?['balance'] is Map
        ? _account!['balance'] as Map
        : <String, dynamic>{};
    return Scaffold(
      appBar: AppBar(title: const Text('Мой аккаунт')),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _error != null
              ? Center(
                  child: Padding(
                    padding: const EdgeInsets.all(24),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(_error!, textAlign: TextAlign.center),
                        const SizedBox(height: 12),
                        ElevatedButton(onPressed: _loadAccount, child: const Text('Повторить')),
                      ],
                    ),
                  ),
                )
              : ListView(
                  padding: const EdgeInsets.all(20),
                  children: [
                    const Icon(Icons.account_circle, size: 72, color: Colors.blue),
                    const SizedBox(height: 12),
                    Text(
                      _account?['email']?.toString() ?? '',
                      textAlign: TextAlign.center,
                      style: const TextStyle(fontSize: 18, fontWeight: FontWeight.bold),
                    ),
                    const SizedBox(height: 24),
                    if (_account?['is_admin'] == true) ...[
                      Card(
                        color: Colors.blue.withValues(alpha: 0.14),
                        child: ListTile(
                          leading: const Icon(Icons.admin_panel_settings, color: Colors.blueAccent),
                          title: const Text('Панель администратора', style: TextStyle(fontWeight: FontWeight.bold)),
                          subtitle: const Text('Пользователи, балансы, статистика и промокоды'),
                          trailing: const Icon(Icons.chevron_right),
                          onTap: () {
                            Navigator.push(
                              context,
                              MaterialPageRoute(builder: (_) => const AdminScreen()),
                            );
                          },
                        ),
                      ),
                      const SizedBox(height: 12),
                    ],
                    Card(
                      child: ListTile(
                        leading: const Icon(Icons.confirmation_number, color: Colors.blue),
                        title: const Text('Доступно проверок'),
                        subtitle: Text('Подарочные: ${balance['gift_checks'] ?? 0}  •  Купленные: ${balance['paid_checks'] ?? 0}'),
                        trailing: Text(
                          '${balance['total_checks'] ?? 0}',
                          style: const TextStyle(fontSize: 24, fontWeight: FontWeight.bold),
                        ),
                      ),
                    ),
                    const SizedBox(height: 12),
                    SizedBox(
                      width: double.infinity,
                      child: ElevatedButton.icon(
                        onPressed: _startingPayment ? null : _startPayment,
                        icon: _startingPayment
                            ? const SizedBox(
                                width: 18,
                                height: 18,
                                child: CircularProgressIndicator(strokeWidth: 2),
                              )
                            : const Icon(Icons.add_card),
                        label: Text(
                          _startingPayment
                              ? 'Создаём оплату…'
                              : 'Купить полный отчёт — 180 ₽',
                        ),
                      ),
                    ),
                    const SizedBox(height: 6),
                    const Text(
                      'Оплата через PayAnyWay / MONETA. Проверка зачисляется только после подтверждения платежа.',
                      textAlign: TextAlign.center,
                      style: TextStyle(color: Colors.white54, fontSize: 11),
                    ),
                    Align(
                      alignment: Alignment.centerRight,
                      child: TextButton.icon(
                        onPressed: _loadAccount,
                        icon: const Icon(Icons.refresh, size: 16),
                        label: const Text('Обновить баланс'),
                      ),
                    ),
                    const SizedBox(height: 20),
                    Card(
                      child: Padding(
                        padding: const EdgeInsets.all(16),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const Text('Активировать промокод',
                                style: TextStyle(fontWeight: FontWeight.bold)),
                            const SizedBox(height: 10),
                            TextField(
                              controller: _promoController,
                              textCapitalization: TextCapitalization.characters,
                              decoration: const InputDecoration(
                                hintText: 'Например, FRIEND10',
                                border: OutlineInputBorder(),
                              ),
                            ),
                            const SizedBox(height: 10),
                            SizedBox(
                              width: double.infinity,
                              child: ElevatedButton(
                                onPressed: _redeemingPromo ? null : _redeemPromo,
                                child: Text(_redeemingPromo ? 'Проверяем...' : 'Активировать'),
                              ),
                            ),
                            if (_promoMessage != null) ...[
                              const SizedBox(height: 8),
                              Text(_promoMessage!, style: const TextStyle(color: Colors.white70)),
                            ],
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(height: 18),
                    const Text('История операций',
                        style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
                    const SizedBox(height: 8),
                    if (_ledger.isEmpty)
                      const Card(
                        child: ListTile(
                          leading: Icon(Icons.receipt_long),
                          title: Text('Операций пока нет'),
                        ),
                      )
                    else
                      ..._ledger.map((entry) {
                        final amount = entry['amount'] is num ? (entry['amount'] as num).toInt() : 0;
                        final date = DateTime.tryParse(entry['created_at']?.toString() ?? '');
                        final dateText = date == null
                            ? ''
                            : '${date.day.toString().padLeft(2, '0')}.${date.month.toString().padLeft(2, '0')}.${date.year}';
                        return Card(
                          child: ListTile(
                            leading: Icon(
                              amount >= 0 ? Icons.add_circle_outline : Icons.remove_circle_outline,
                              color: amount >= 0 ? Colors.greenAccent : Colors.orangeAccent,
                            ),
                            title: Text(entry['description']?.toString() ?? 'Операция'),
                            subtitle: Text(dateText),
                            trailing: Text(amount > 0 ? '+$amount' : '$amount'),
                          ),
                        );
                      }),
                    const SizedBox(height: 24),
                    SizedBox(
                      height: 50,
                      child: OutlinedButton.icon(
                        onPressed: _loggingOut ? null : _logout,
                        icon: const Icon(Icons.logout),
                        label: Text(_loggingOut ? 'Выходим...' : 'Выйти из аккаунта'),
                      ),
                    ),
                  ],
                ),
    );
  }
}

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  final TextEditingController _plateController = TextEditingController();
  final TextEditingController _vinController = TextEditingController();
  int _selectedIndex = 0;
  bool _isChecking = false;

  @override
  void dispose() {
    _plateController.dispose();
    _vinController.dispose();
    super.dispose();
  }

  Future<void> _checkCar() async {
    if (_isChecking) return;
    final plate = _plateController.text.trim().toUpperCase();
    final vin = _vinController.text.trim().toUpperCase();

    if (plate.isEmpty && vin.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Введите госномер или VIN автомобиля')),
      );
      return;
    }
    if (vin.isNotEmpty && vin.length != 17) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('VIN должен содержать 17 символов')),
      );
      return;
    }
    if (vin.isNotEmpty && RegExp(r'[^A-HJ-NPR-Z0-9]').hasMatch(vin)) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('VIN содержит недопустимые символы')),
      );
      return;
    }

    setState(() => _isChecking = true);
    try {
      final result = await AutoCheckApi.checkCar(
        vin: vin.isEmpty ? null : vin,
        plate: plate.isEmpty ? null : plate,
      );
      await VehicleStore.saveCheck(vin: vin, plate: plate, result: result);
      if (!mounted) return;
      await Navigator.push(
        context,
        MaterialPageRoute(
          builder: (_) => ShortReportScreen(
            vin: vin,
            plate: plate,
            result: result,
            onInsufficientBalance: () => Navigator.of(context).push(
              MaterialPageRoute(builder: (_) => const AccountScreen()),
            ),
          ),
        ),
      );
    } catch (error) {
      if (!mounted) return;
      final message = error.toString();
      final normalized = message.toLowerCase();
      final freeLimitReached =
          normalized.contains('лимит бесплатных кратких проверок') ||
          (normalized.contains('лимит') &&
              normalized.contains('кратк') &&
              normalized.contains('сегодня'));

      if (freeLimitReached) {
        final openFullReport = await showDialog<bool>(
          context: context,
          builder: (dialogContext) => AlertDialog(
            title: const Text('Бесплатный лимит исчерпан'),
            content: const Text(
              'Бесплатные краткие проверки на сегодня закончились. '
              'Вы можете оформить платный полный отчёт за 180 ₽ — '
              'для него используется отдельный платный сценарий.',
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.pop(dialogContext, false),
                child: const Text('Не сейчас'),
              ),
              FilledButton.icon(
                onPressed: () => Navigator.pop(dialogContext, true),
                icon: const Icon(Icons.description_outlined),
                label: const Text('Полный отчёт за 180 ₽'),
              ),
            ],
          ),
        );

        if (openFullReport == true && mounted) {
          await Navigator.push(
            context,
            MaterialPageRoute(
              builder: (_) => Scaffold(
                appBar: AppBar(title: const Text('Полный отчёт AutoCheck')),
                body: ListView(
                  padding: const EdgeInsets.all(16),
                  children: [
                    FullReportAction(
                      vin: vin,
                      plate: plate,
                      onInsufficientBalance: () => Navigator.of(context).push(
                        MaterialPageRoute(builder: (_) => const AccountScreen()),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          );
        }
      } else {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Краткая проверка не выполнена: $error')),
        );
      }
    } finally {
      if (mounted) setState(() => _isChecking = false);
    }
  }

  void _openPackages() {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: const Color(0xFF202B3D),
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
      ),
      builder: (context) => const _PackagesSheet(),
    );
  }

  Widget _buildHome() {
    return ListView(
      padding: const EdgeInsets.fromLTRB(20, 12, 20, 28),
      children: [
        Row(
          children: [
            Container(
              width: 44,
              height: 44,
              decoration: BoxDecoration(
                color: const Color(0xFF2563EB).withValues(alpha: 0.18),
                borderRadius: BorderRadius.circular(14),
              ),
              child: const Icon(Icons.directions_car_filled, color: Color(0xFF60A5FA), size: 25),
            ),
            const SizedBox(width: 12),
            const Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('AutoCheck', style: TextStyle(fontSize: 21, fontWeight: FontWeight.w800, letterSpacing: 0.2)),
                  Text('Контроль истории автомобиля', style: TextStyle(color: Colors.white60, fontSize: 12)),
                ],
              ),
            ),
            IconButton(
              tooltip: 'Профиль',
              onPressed: () => setState(() => _selectedIndex = 3),
              icon: const Icon(Icons.account_circle_outlined, size: 27),
            ),
          ],
        ),
        const SizedBox(height: 26),
        const Text('Проверяйте с уверенностью', style: TextStyle(fontSize: 25, height: 1.15, fontWeight: FontWeight.w800)),
        const SizedBox(height: 7),
        const Text('Узнайте историю автомобиля до покупки', style: TextStyle(color: Colors.white60)),
        const SizedBox(height: 14),
        FutureBuilder<Map<String, dynamic>>(
          future: AuthApi.me(),
          builder: (context, snapshot) {
            final balance = snapshot.data?['balance'];
            final total = balance is Map ? (balance['total_checks'] ?? 0) : 0;
            return Card(
              color: const Color(0xFF202B3D),
              child: ListTile(
                leading: const Icon(Icons.account_balance_wallet_outlined, color: Color(0xFF60A5FA)),
                title: const Text('Баланс проверок'),
                subtitle: Text(snapshot.hasError
                    ? 'Не удалось загрузить баланс'
                    : 'Доступно проверок'),
                trailing: snapshot.connectionState != ConnectionState.done
                    ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
                    : Text('$total', style: const TextStyle(fontSize: 22, fontWeight: FontWeight.bold)),
                onTap: () => setState(() => _selectedIndex = 3),
              ),
            );
          },
        ),
        const SizedBox(height: 8),
        const SizedBox(height: 22),
        Container(
          padding: const EdgeInsets.all(18),
          decoration: BoxDecoration(
            gradient: const LinearGradient(
              colors: [Color(0xFF1E3A70), Color(0xFF17243A)],
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
            ),
            borderRadius: BorderRadius.circular(22),
            border: Border.all(color: const Color(0xFF477FE5).withValues(alpha: 0.45)),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  const Expanded(
                    child: Text('Проверка автомобиля', style: TextStyle(fontSize: 19, fontWeight: FontWeight.bold)),
                  ),
                  Icon(Icons.verified_user_outlined, color: Colors.blue.shade200, size: 27),
                ],
              ),
              const SizedBox(height: 6),
              const Text('Введите госномер или VIN', style: TextStyle(color: Colors.white70, fontSize: 13)),
              const SizedBox(height: 18),
              TextField(
                controller: _plateController,
                maxLength: 9,
                textCapitalization: TextCapitalization.characters,
                inputFormatters: [
                  TextInputFormatter.withFunction((oldValue, newValue) {
                    final value = newValue.text.toUpperCase().replaceAll(RegExp(r'[^АВЕКМНОРСТУХ0-9]'), '');
                    return TextEditingValue(text: value, selection: TextSelection.collapsed(offset: value.length));
                  }),
                ],
                decoration: InputDecoration(
                  counterText: '',
                  filled: true,
                  fillColor: const Color(0xFF101A2B),
                  labelText: 'Государственный номер',
                  hintText: 'А123АА777',
                  prefixIcon: const Icon(Icons.directions_car_outlined),
                  border: OutlineInputBorder(borderRadius: BorderRadius.circular(14), borderSide: BorderSide.none),
                ),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: _vinController,
                maxLength: 17,
                textCapitalization: TextCapitalization.characters,
                inputFormatters: [
                  TextInputFormatter.withFunction((oldValue, newValue) {
                    final value = newValue.text.toUpperCase().replaceAll(RegExp(r'[^A-HJ-NPR-Z0-9]'), '');
                    return TextEditingValue(text: value, selection: TextSelection.collapsed(offset: value.length));
                  }),
                ],
                decoration: InputDecoration(
                  counterText: '',
                  filled: true,
                  fillColor: const Color(0xFF101A2B),
                  labelText: 'VIN автомобиля',
                  hintText: '17 символов',
                  prefixIcon: const Icon(Icons.numbers),
                  border: OutlineInputBorder(borderRadius: BorderRadius.circular(14), borderSide: BorderSide.none),
                ),
              ),
              const SizedBox(height: 16),
              SizedBox(
                width: double.infinity,
                height: 54,
                child: FilledButton.icon(
                  onPressed: _isChecking ? null : _checkCar,
                  icon: _isChecking
                      ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                      : const Icon(Icons.search),
                  label: Text(_isChecking ? 'Открываем...' : 'Выполнить краткую проверку', style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
                  style: FilledButton.styleFrom(
                    backgroundColor: const Color(0xFF3478F6),
                    foregroundColor: Colors.white,
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                  ),
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 24),
        const Text('Быстрый доступ', style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
        const SizedBox(height: 12),
        Row(
          children: [
            Expanded(child: _ShortcutCard(
              icon: Icons.directions_car_outlined,
              title: 'Мой гараж',
              subtitle: 'Сохранённые авто',
              onTap: () => setState(() => _selectedIndex = 1),
            )),
            const SizedBox(width: 12),
            Expanded(child: _ShortcutCard(
              icon: Icons.history,
              title: 'История',
              subtitle: 'Ваши отчёты',
              onTap: () => setState(() => _selectedIndex = 2),
            )),
          ],
        ),
        const SizedBox(height: 12),
        _ActionCard(
          icon: Icons.card_giftcard,
          title: 'Промокоды и подарки',
          subtitle: 'Активируйте код и получите проверки на баланс',
          trailing: const Icon(Icons.chevron_right, color: Colors.white54),
          onTap: () => setState(() => _selectedIndex = 3),
        ),
        const SizedBox(height: 10),
        _ActionCard(
          icon: Icons.workspace_premium_outlined,
          title: 'Выгодные пакеты проверок',
          subtitle: '10 проверок по более выгодной цене',
          trailing: const Icon(Icons.chevron_right, color: Colors.white54),
          onTap: _openPackages,
        ),
        const SizedBox(height: 18),
        const Center(
          child: Text('Данные отчёта зависят от подключённых источников', textAlign: TextAlign.center, style: TextStyle(color: Colors.white38, fontSize: 11)),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final pages = <Widget>[
      _buildHome(),
      const VehicleHistoryScreen(initialTab: 1),
      const VehicleHistoryScreen(initialTab: 0),
      const AccountScreen(),
    ];

    return Scaffold(
      body: IndexedStack(index: _selectedIndex, children: pages),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _selectedIndex,
        onDestinationSelected: (index) => setState(() => _selectedIndex = index),
        backgroundColor: const Color(0xFF151E2D),
        indicatorColor: const Color(0xFF2563EB).withValues(alpha: 0.28),
        labelBehavior: NavigationDestinationLabelBehavior.alwaysShow,
        destinations: const [
          NavigationDestination(icon: Icon(Icons.home_outlined), selectedIcon: Icon(Icons.home), label: 'Главная'),
          NavigationDestination(icon: Icon(Icons.garage), selectedIcon: Icon(Icons.garage), label: 'Гараж'),
          NavigationDestination(icon: Icon(Icons.history), selectedIcon: Icon(Icons.history), label: 'История'),
          NavigationDestination(icon: Icon(Icons.person_outline), selectedIcon: Icon(Icons.person), label: 'Профиль'),
        ],
      ),
    );
  }
}

class _ShortcutCard extends StatelessWidget {
  final IconData icon;
  final String title;
  final String subtitle;
  final VoidCallback onTap;

  const _ShortcutCard({required this.icon, required this.title, required this.subtitle, required this.onTap});

  @override
  Widget build(BuildContext context) {
    return Material(
      color: const Color(0xFF202B3D),
      borderRadius: BorderRadius.circular(17),
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(17),
        child: Padding(
          padding: const EdgeInsets.all(15),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Icon(icon, color: const Color(0xFF60A5FA), size: 25),
              const SizedBox(height: 13),
              Text(title, style: const TextStyle(fontWeight: FontWeight.bold)),
              const SizedBox(height: 3),
              Text(subtitle, style: const TextStyle(color: Colors.white54, fontSize: 11)),
            ],
          ),
        ),
      ),
    );
  }
}

class _ActionCard extends StatelessWidget {
  final IconData icon;
  final String title;
  final String subtitle;
  final Widget trailing;
  final VoidCallback onTap;

  const _ActionCard({required this.icon, required this.title, required this.subtitle, required this.trailing, required this.onTap});

  @override
  Widget build(BuildContext context) {
    return Card(
      color: const Color(0xFF202B3D),
      margin: EdgeInsets.zero,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
      child: ListTile(
        contentPadding: const EdgeInsets.symmetric(horizontal: 15, vertical: 5),
        leading: Icon(icon, color: const Color(0xFF60A5FA), size: 27),
        title: Text(title, style: const TextStyle(fontWeight: FontWeight.w600)),
        subtitle: Text(subtitle, style: const TextStyle(color: Colors.white60, fontSize: 12)),
        trailing: trailing,
        onTap: onTap,
      ),
    );
  }
}

class _PackagesSheet extends StatelessWidget {
  const _PackagesSheet();

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(22, 24, 22, 28),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text('Пакеты проверок', style: TextStyle(fontSize: 22, fontWeight: FontWeight.bold)),
            const SizedBox(height: 8),
            const Text('Планируем сделать пакет из 10 проверок выгоднее, чем покупка каждой проверки отдельно.', style: TextStyle(color: Colors.white70)),
            const SizedBox(height: 18),
            Container(
              padding: const EdgeInsets.all(17),
              decoration: BoxDecoration(
                color: const Color(0xFF17243A),
                borderRadius: BorderRadius.circular(17),
                border: Border.all(color: const Color(0xFF3478F6).withValues(alpha: 0.55)),
              ),
              child: const Row(
                children: [
                  Icon(Icons.workspace_premium, color: Color(0xFF60A5FA), size: 34),
                  SizedBox(width: 14),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text('Пакет «10 проверок»', style: TextStyle(fontSize: 17, fontWeight: FontWeight.bold)),
                        SizedBox(height: 4),
                        Text('Специальная цена за одну проверку', style: TextStyle(color: Colors.white70, fontSize: 12)),
                      ],
                    ),
                  ),
                  Text('Скоро', style: TextStyle(color: Color(0xFF60A5FA), fontWeight: FontWeight.bold)),
                ],
              ),
            ),
            const SizedBox(height: 14),
            const Text('Покупка станет доступна после подключения платёжной системы. Сейчас мы не списываем деньги и не принимаем оплату в приложении.', style: TextStyle(color: Colors.white54, fontSize: 12)),
            const SizedBox(height: 18),
            FilledButton(onPressed: () => Navigator.pop(context), child: const Text('Понятно')),
          ],
        ),
      ),
    );
  }
}

class FullReportOnlyScreen extends StatelessWidget {
  final String vin;
  final String plate;

  const FullReportOnlyScreen({
    super.key,
    required this.vin,
    required this.plate,
  });

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Полный отчёт AutoCheck')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          FullReportAction(
            vin: vin,
            plate: plate,
            onInsufficientBalance: () => Navigator.of(context).push(
              MaterialPageRoute(builder: (_) => const AccountScreen()),
            ),
          ),
        ],
      ),
    );
  }
}

class ReportScreen extends StatelessWidget {
  final String plate;
  final String vin;
  final Map<String, dynamic> result;

  const ReportScreen({
    super.key,
    required this.plate,
    required this.vin,
    required this.result,
  });

  Widget _vehicleInfoRow(String label, String value) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Expanded(child: Text(label, style: const TextStyle(color: Colors.white60))),
          const SizedBox(width: 12),
          Flexible(child: Text(value, textAlign: TextAlign.end, style: const TextStyle(fontWeight: FontWeight.w600))),
        ],
      ),
    );
  }

  Widget _buildRiskSummary(Map<String, dynamic> report) {
    final sections = report['sections'] is Map
        ? report['sections'] as Map
        : <dynamic, dynamic>{};
    final relevant = ['accidents', 'restrictions', 'pledge', 'mileage'];
    final connected = relevant
        .map((key) => sections[key])
        .where((section) => section is Map && section['status'] != 'not_connected')
        .length;
    final flagged = relevant
        .map((key) => sections[key])
        .where((section) => section is Map && section['status'] == 'found')
        .length;

    final String heading;
    final String description;
    final IconData icon;
    final Color color;
    if (connected == 0) {
      heading = 'Оценка риска пока невозможна';
      description = 'Основные источники истории ещё не подключены. Отсутствие данных не означает, что автомобиль юридически чист.';
      icon = Icons.help_outline;
      color = Colors.orangeAccent;
    } else if (flagged > 0) {
      heading = 'Есть записи, требующие внимания';
      description = 'В одном или нескольких разделах найдены сведения. Изучите детали и проверьте документы перед покупкой.';
      icon = Icons.warning_amber_rounded;
      color = Colors.orangeAccent;
    } else {
      heading = 'По подключённым источникам совпадений не найдено';
      description = 'Это не гарантия отсутствия проблем: часть источников может быть недоступна или не подключена.';
      icon = Icons.info_outline;
      color = Colors.lightBlueAccent;
    }

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(icon, color: color, size: 30),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(heading, style: TextStyle(fontWeight: FontWeight.bold, color: color)),
                  const SizedBox(height: 6),
                  Text(description, style: const TextStyle(fontSize: 13)),
                  const SizedBox(height: 6),
                  Text('Проверено основных разделов: $connected из ${relevant.length}',
                      style: const TextStyle(color: Colors.white60, fontSize: 12)),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  String _sectionStatus(Map<String, dynamic> sections, String key) {
    final section = sections[key];
    if (section is! Map) return 'Данные отсутствуют';
    switch (section['status']) {
      case 'found':
        return 'Есть сведения — требуется изучение';
      case 'not_found':
        return 'Совпадений не найдено в источнике';
      case 'error':
        return 'Не удалось получить сведения';
      case 'not_connected':
        return 'Источник пока не подключён';
      default:
        return section['message']?.toString() ?? 'Статус неизвестен';
    }
  }

  Widget reportItem(String title, String status) {
  return Card(
    margin: const EdgeInsets.only(bottom: 10),
    color: const Color(0xFF1B263B),
    shape: RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(14),
    ),
    child: ListTile(
      contentPadding: const EdgeInsets.symmetric(
        horizontal: 16,
        vertical: 8,
      ),
      leading: Container(
        width: 42,
        height: 42,
        decoration: BoxDecoration(
          color: Colors.blue.withValues(alpha: 0.15),
          shape: BoxShape.circle,
        ),
        child: const Icon(
          Icons.info_outline,
          color: Colors.blue,
        ),
      ),
      title: Text(
        title,
        style: const TextStyle(
          fontWeight: FontWeight.bold,
        ),
      ),
      subtitle: Padding(
        padding: const EdgeInsets.only(top: 6),
        child: Row(
          children: [
            const Icon(
              Icons.hourglass_empty,
              size: 15,
              color: Colors.orangeAccent,
            ),
            const SizedBox(width: 6),
            Expanded(
              child: Text(
                status,
                style: const TextStyle(
                  color: Colors.orangeAccent,
                  fontSize: 12,
                ),
              ),
            ),
          ],
        ),
      ),
      trailing: const Icon(
        Icons.chevron_right,
        color: Colors.white54,
      ),
    ),
  );
}

  @override
  Widget build(BuildContext context) {
    final report = result['report'] is Map
        ? result['report'] as Map<String, dynamic>
        : <String, dynamic>{};
    final vehicle = report['vehicle'] is Map
        ? report['vehicle'] as Map<String, dynamic>
        : <String, dynamic>{};
    final sections = report['sections'] is Map
        ? report['sections'] as Map<String, dynamic>
        : <String, dynamic>{};
    final precheck = result['precheck'] is Map
        ? Map<String, dynamic>.from(result['precheck'] as Map)
        : <String, dynamic>{};
    String? firstValue(List<String> keys) {
      for (final key in keys) {
        final value = precheck[key];
        if (value != null && value.toString().trim().isNotEmpty) {
          return value.toString().trim();
        }
      }
      return null;
    }
    final make = vehicle['make']?.toString() ?? firstValue(['Marka', 'make', 'brand']);
    final model = vehicle['model']?.toString() ?? firstValue(['Model', 'model']);
    final year = vehicle['year']?.toString() ?? firstValue(['Year', 'year']);
    final color = firstValue(['Color', 'color']);
    final volume = firstValue(['Volume', 'volume']);
    final horsePower = firstValue(['HorsePower', 'horsePower', 'power']);
    final imageUrl = firstValue(['Image', 'image']);
    final displayVin = vin.isNotEmpty ? vin : (firstValue(['Vin', 'VIN', 'vin']) ?? '');
    final displayPlate = plate.isNotEmpty ? plate : (firstValue(['Number', 'number']) ?? '');

    return Scaffold(
      appBar: AppBar(
        title: const Text('Отчёт AutoCheck'),
        actions: [
          IconButton(
            tooltip: 'Добавить / убрать из избранного',
            icon: const Icon(Icons.star_border),
            onPressed: () async {
              final saved = await VehicleStore.toggleFavorite(
                vin: vin,
                plate: plate,
                result: result,
              );
              if (context.mounted) {
                ScaffoldMessenger.of(context).showSnackBar(
                  SnackBar(content: Text(saved
                      ? 'Автомобиль добавлен в избранное'
                      : 'Автомобиль удалён из избранного')),
                );
              }
            },
          ),
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          const Text(
            'Предварительная проверка',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 24, fontWeight: FontWeight.bold),
          ),
          const SizedBox(height: 6),
          const Text(
            'Основные сведения об автомобиле',
            textAlign: TextAlign.center,
            style: TextStyle(color: Colors.white60),
          ),
          const SizedBox(height: 18),
          Card(
            clipBehavior: Clip.antiAlias,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (imageUrl != null && imageUrl.startsWith('http'))
                  SizedBox(
                    height: 170,
                    child: Image.network(
                      imageUrl,
                      fit: BoxFit.cover,
                      errorBuilder: (_, __, ___) => const Center(
                        child: Icon(Icons.directions_car, size: 72, color: Colors.blue),
                      ),
                    ),
                  )
                else
                  const SizedBox(
                    height: 110,
                    child: Center(child: Icon(Icons.directions_car, size: 66, color: Colors.blue)),
                  ),
                Padding(
                  padding: const EdgeInsets.all(16),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        [make, model].where((value) => value != null && value.isNotEmpty).join(' ').isEmpty
                            ? 'Автомобиль'
                            : [make, model].where((value) => value != null && value.isNotEmpty).join(' '),
                        style: const TextStyle(fontSize: 22, fontWeight: FontWeight.bold),
                      ),
                      const SizedBox(height: 5),
                      Text(
                        [
                          if (year != null && year.isNotEmpty) year,
                          if (color != null && color.isNotEmpty) color,
                        ].join(' • ').isEmpty ? 'Характеристики уточняются' : [
                          if (year != null && year.isNotEmpty) year,
                          if (color != null && color.isNotEmpty) color,
                        ].join(' • '),
                        style: const TextStyle(color: Colors.white70),
                      ),
                      const Divider(height: 24),
                      if (displayPlate.isNotEmpty) _vehicleInfoRow('Госномер', displayPlate),
                      if (displayVin.isNotEmpty) _vehicleInfoRow('VIN', displayVin),
                      if (volume != null) _vehicleInfoRow('Объём двигателя', '$volume см³'),
                      if (horsePower != null) _vehicleInfoRow('Мощность', '$horsePower л.с.'),
                    ],
                  ),
                ),
              ],
            ),
          ),
          Card(
            color: const Color(0xFF17243A),
            child: const ListTile(
              leading: Icon(Icons.info_outline, color: Colors.lightBlueAccent),
              title: Text('Это предварительная проверка'),
              subtitle: Text(
                'История ДТП, ограничения и другие юридически значимые сведения проверяются в полном отчёте.',
              ),
            ),
          ),

          _buildRiskSummary(report),

          const SizedBox(height: 12),

          OutlinedButton.icon(
            onPressed: () async {
              try {
                await ReportPdfService.share(plate: plate, vin: vin, result: result);
              } catch (error) {
                if (context.mounted) {
                  ScaffoldMessenger.of(context).showSnackBar(
                    SnackBar(content: Text('Не удалось сформировать PDF: $error')),
                  );
                }
              }
            },
            icon: const Icon(Icons.picture_as_pdf),
            label: const Text('Сохранить или отправить отчёт PDF'),
          ),

          const SizedBox(height: 20),

          const Text(
            'Результаты проверки',
            style: TextStyle(
              fontSize: 20,
              fontWeight: FontWeight.bold,
            ),
          ),

          reportItem(
            'История ДТП',
            _sectionStatus(sections, 'accidents'),
          ),
          reportItem(
            'Ограничения ГИБДД',
            _sectionStatus(sections, 'restrictions'),
          ),
          reportItem(
            'Залог автомобиля',
            _sectionStatus(sections, 'pledge'),
          ),
          reportItem(
            'История пробега',
            _sectionStatus(sections, 'mileage'),
          ),

          const SizedBox(height: 12),

          Card(
            child: ListTile(
              leading: const Icon(Icons.checklist, color: Colors.blue, size: 30),
              title: const Text('Чек-лист осмотра автомобиля'),
              subtitle: const Text('Проверяйте кузов, двигатель, документы и другие узлы перед покупкой.'),
              trailing: const Icon(Icons.chevron_right),
              onTap: () {
                final vehicleId = vin.isNotEmpty ? vin : plate;
                Navigator.push(
                  context,
                  MaterialPageRoute(
                    builder: (_) => InspectionChecklistScreen(vehicleId: vehicleId),
                  ),
                );
              },
            ),
          ),

          const SizedBox(height: 20),

          FullReportAction(
            vin: vin,
            plate: plate,
            onInsufficientBalance: () => Navigator.of(context).push(
              MaterialPageRoute(builder: (_) => const AccountScreen()),
            ),
          ),
          const SizedBox(height: 12),

          Card(
            color: Colors.blue.withValues(alpha: 0.10),
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  const Icon(Icons.description_outlined, size: 38, color: Colors.blue),
                  const SizedBox(height: 8),
                  const Text(
                    'Покупаете этот автомобиль?',
                    textAlign: TextAlign.center,
                    style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold),
                  ),
                  const SizedBox(height: 6),
                  const Text(
                    'Подготовьте договор купли-продажи. Данные автомобиля из отчёта уже будут заполнены.',
                    textAlign: TextAlign.center,
                  ),
                  const SizedBox(height: 14),
                  ElevatedButton.icon(
                    icon: const Icon(Icons.picture_as_pdf),
                    label: const Text('Составить договор купли-продажи'),
                    onPressed: () {
                      Navigator.push(
                        context,
                        MaterialPageRoute(
                          builder: (_) => SaleContractScreen(
                            vehicle: vehicle,
                            plate: plate,
                            vin: vin,
                          ),
                        ),
                      );
                    },
                  ),
                ],
              ),
            ),
          ),

          const SizedBox(height: 20),
        ],
      ),
    );
  }
}