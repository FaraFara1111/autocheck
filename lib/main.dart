import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'services/autocheck_api.dart';
import 'services/auth_api.dart';
import 'screens/sale_contract_screen.dart';
import 'screens/vehicle_history_screen.dart';
import 'screens/inspection_checklist_screen.dart';
import 'screens/admin_screen.dart';
import 'services/vehicle_store.dart';
import 'services/report_pdf.dart';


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
    String? token;
    try {
      token = await AuthApi.readToken();
    } catch (error) {
      if (mounted) setState(() {
        _signedIn = false;
        _loading = false;
        _error = 'Не удалось прочитать сохранённую сессию: $error';
      });
      return;
    }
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
  Map<String, dynamic> _pricing = {};
  final _promoController = TextEditingController();
  String? _error;
  String? _promoMessage;
  bool _loading = true;
  bool _loggingOut = false;
  bool _redeemingPromo = false;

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
      final results = await Future.wait([
        AuthApi.me(),
        AuthApi.walletHistory(),
        AuthApi.walletPricing(),
      ]);
      final data = results[0] as Map<String, dynamic>;
      final ledger = results[1] as List<Map<String, dynamic>>;
      final pricing = results[2] as Map<String, dynamic>;
      if (mounted) setState(() {
        _account = data;
        _ledger = ledger;
        _pricing = pricing;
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

  Future<void> _showTopUpInfo() async {
    if (_pricing['test_topups_enabled'] != true) {
      await showDialog<void>(
        context: context,
        builder: (dialogContext) => AlertDialog(
          title: const Text('Пополнение баланса'),
          content: const Text(
            'Реальные платежи пока не подключены. Сейчас приложение не принимает деньги. Для тестирования можно включить безопасный тестовый режим на сервере.',
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(dialogContext), child: const Text('Понятно')),
          ],
        ),
      );
      return;
    }

    final amount = await showDialog<int>(
      context: context,
      builder: (dialogContext) => SimpleDialog(
        title: const Text('Тестовое пополнение'),
        children: [
          const Padding(
            padding: EdgeInsets.fromLTRB(24, 0, 24, 8),
            child: Text('Это виртуальные средства для проверки приложения. Реальные деньги не списываются.'),
          ),
          for (final value in [100, 300, 500, 1000, 2000])
            SimpleDialogOption(
              onPressed: () => Navigator.pop(dialogContext, value),
              child: Text('Пополнить на $value ₽'),
            ),
        ],
      ),
    );
    if (amount == null) return;

    try {
      await AuthApi.testTopUp(
        amountRub: amount,
        requestId: DateTime.now().microsecondsSinceEpoch.toString(),
      );
      await _loadAccount();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Тестовый баланс пополнен на $amount ₽')),
        );
      }
    } catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(error.toString())),
        );
      }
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
    final rubleBalance = (balance['balance_rub'] as num?)?.toInt() ?? 0;
    final nextPrice = (_pricing['next_report_price_rub'] as num?)?.toInt() ??
        (balance['next_report_price_rub'] as num?)?.toInt() ?? 200;
    final customerTier = _pricing['tier']?.toString() ?? balance['tier']?.toString() ?? 'Новый клиент';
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
                      color: const Color(0xFF17243A),
                      child: Padding(
                        padding: const EdgeInsets.all(16),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const Text('Денежный баланс', style: TextStyle(color: Colors.white70)),
                            const SizedBox(height: 5),
                            Text('$rubleBalance ₽', style: const TextStyle(fontSize: 30, fontWeight: FontWeight.w800)),
                            const SizedBox(height: 8),
                            Text('Следующая полная проверка: $nextPrice ₽', style: const TextStyle(color: Colors.lightBlueAccent)),
                            Text('Статус: $customerTier', style: const TextStyle(color: Colors.white60, fontSize: 12)),
                            const SizedBox(height: 12),
                            SizedBox(
                              width: double.infinity,
                              child: FilledButton.icon(
                                onPressed: _showTopUpInfo,
                                icon: const Icon(Icons.add_card),
                                label: Text(_pricing['test_topups_enabled'] == true ? 'Тестовое пополнение' : 'Пополнить баланс'),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(height: 12),
                    Card(
                      child: Padding(
                        padding: const EdgeInsets.all(16),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const Text('Персональные скидки', style: TextStyle(fontSize: 17, fontWeight: FontWeight.bold)),
                            const SizedBox(height: 6),
                            Text(
                              "Успешных платных отчётов: ${_pricing['successful_paid_reports'] ?? balance['successful_paid_reports'] ?? 0}. Следующий отчёт №${_pricing['next_report_number'] ?? balance['next_report_number'] ?? 1}.",
                              style: const TextStyle(color: Colors.white70, fontSize: 12),
                            ),
                            const SizedBox(height: 10),
                            ...((_pricing['pricing'] is List) ? (_pricing['pricing'] as List) : const [])
                                .whereType<Map>()
                                .map((tier) {
                              final from = tier['from_report'] ?? 1;
                              final to = tier['to_report'];
                              final price = tier['price_rub'] ?? 0;
                              final range = to == null ? 'С $from-го отчёта' : (from == to ? 'Отчёт №$from' : 'Отчёты №$from–$to');
                              final current = (_pricing['next_report_number'] as num?)?.toInt() ?? 1;
                              final active = current >= (from as num).toInt() && (to == null || current <= (to as num).toInt());
                              return Padding(
                                padding: const EdgeInsets.symmetric(vertical: 4),
                                child: Row(
                                  children: [
                                    Expanded(child: Text(range, style: TextStyle(color: active ? Colors.lightBlueAccent : Colors.white70, fontWeight: active ? FontWeight.bold : FontWeight.normal))),
                                    Text('$price ₽', style: TextStyle(fontWeight: FontWeight.bold, color: active ? Colors.lightBlueAccent : Colors.white)),
                                  ],
                                ),
                              );
                            }),
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(height: 12),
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
                        final amountRub = entry['amount_rub'] is num ? (entry['amount_rub'] as num).toInt() : 0;
                        final date = DateTime.tryParse(entry['created_at']?.toString() ?? '');
                        final dateText = date == null
                            ? ''
                            : '${date.day.toString().padLeft(2, '0')}.${date.month.toString().padLeft(2, '0')}.${date.year}';
                        return Card(
                          child: ListTile(
                            leading: Icon(
                              (amountRub != 0 ? amountRub : amount) >= 0 ? Icons.add_circle_outline : Icons.remove_circle_outline,
                              color: (amountRub != 0 ? amountRub : amount) >= 0 ? Colors.greenAccent : Colors.orangeAccent,
                            ),
                            title: Text(entry['description']?.toString() ?? 'Операция'),
                            subtitle: Text(dateText),
                            trailing: Text(
                              amountRub != 0
                                  ? '${amountRub > 0 ? '+' : ''}$amountRub ₽'
                                  : amount != 0
                                      ? '${amount > 0 ? '+' : ''}$amount провер.'
                                      : (entry['entry_type'] == 'report_charge_completed' ? 'Готово' : ''),
                            ),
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
          builder: (_) => ReportScreen(plate: plate, vin: vin, result: result),
        ),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Не удалось выполнить проверку: $e')),
      );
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
                  label: Text(_isChecking ? 'Проверяем...' : 'Проверить автомобиль', style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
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
          title: 'Скидки на проверки',
          subtitle: 'Чем больше проверок — тем ниже цена',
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
            const Text('Скидки AutoCheck', style: TextStyle(fontSize: 22, fontWeight: FontWeight.bold)),
            const SizedBox(height: 8),
            const Text('Стоимость каждой следующей полной проверки уменьшается. Уровень скидки сохраняется за аккаунтом навсегда.', style: TextStyle(color: Colors.white70)),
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
                        Text('Ваша цена за полный отчёт', style: TextStyle(fontSize: 17, fontWeight: FontWeight.bold)),
                        SizedBox(height: 4),
                        Text('200 ₽ → 180 ₽ → 170 ₽ → 160 ₽ → 150 ₽', style: TextStyle(color: Colors.white70, fontSize: 12)),
                      ],
                    ),
                  ),
                  Text('VIP от 20', style: TextStyle(color: Color(0xFF60A5FA), fontWeight: FontWeight.bold)),
                ],
              ),
            ),
            const SizedBox(height: 14),
            const Text('Первая проверка — 200 ₽; 2–4-я — 180 ₽; 5–9-я — 170 ₽; 10–19-я — 160 ₽; с 20-й — 150 ₽. Пополнение кошелька появится после подключения платёжной системы.', style: TextStyle(color: Colors.white54, fontSize: 12)),
            const SizedBox(height: 18),
            FilledButton(onPressed: () => Navigator.pop(context), child: const Text('Понятно')),
          ],
        ),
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
    final make = vehicle['make']?.toString();
    final model = vehicle['model']?.toString();
    final year = vehicle['year']?.toString();
    final category = vehicle['category']?.toString();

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
          const Icon(
            Icons.directions_car,
            size: 65,
            color: Colors.blue,
          ),
          const Text(
            'Краткий отчёт',
            textAlign: TextAlign.center,
            style: TextStyle(
              fontSize: 25,
              fontWeight: FontWeight.bold,
            ),
          ),
          const SizedBox(height: 20),

          Card(
            child: ListTile(
              title: const Text('Госномер'),
              subtitle: Text(
                plate.isEmpty ? 'Не указан' : plate,
              ),
            ),
          ),

          Card(
            child: ListTile(
              title: const Text('VIN'),
              subtitle: Text(
                vin.isEmpty ? 'Не указан' : vin,
              ),
            ),
          ),
          Card(
  elevation: 3,
  child: Padding(
    padding: const EdgeInsets.all(16),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text(
          'Характеристики автомобиля',
          style: TextStyle(
            fontSize: 19,
            fontWeight: FontWeight.bold,
          ),
        ),
        const Divider(height: 25),
        if (category != null && category.isNotEmpty)
          ListTile(
            leading: const Icon(Icons.category),
            title: const Text('Тип кузова / категория'),
            subtitle: Text(category),
          ),
        ListTile(
          leading: const Icon(Icons.directions_car),
          title: const Text('Марка'),
          subtitle: Text(make == null || make.isEmpty ? 'Пока не определена' : make),
        ),
        ListTile(
          leading: const Icon(Icons.car_rental),
          title: const Text('Модель'),
          subtitle: Text(model == null || model.isEmpty ? 'Пока не определена' : model),
        ),
        ListTile(
          leading: const Icon(Icons.calendar_today),
          title: const Text('Год выпуска'),
          subtitle: Text(year == null || year.isEmpty ? 'Пока не определён' : year),
        ),
      ],
    ),
  ),
),

          Card(
            color: Colors.blue.withValues(alpha: 0.12),
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    'Ответ сервера: ${result['status'] ?? 'получен'}',
                    style: const TextStyle(fontWeight: FontWeight.bold),
                  ),
                  if (result['message'] != null) ...[
                    const SizedBox(height: 6),
                    Text(result['message'].toString()),
                  ],
                ],
              ),
            ),
          ),

          const SizedBox(height: 12),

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

          Card(
            color: Colors.blue.withValues(alpha: 0.15),
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                children: [
                  const Icon(
                    Icons.lock,
                    size: 40,
                    color: Colors.blue,
                  ),
                  const SizedBox(height: 10),
                  const Text(
                    'Полный отчёт AutoCheck',
                    style: TextStyle(
                      fontSize: 20,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                  const SizedBox(height: 8),
                  const Text(
                    'Подробная история автомобиля, '
                    'регистрации, ДТП и другие сведения.',
                    textAlign: TextAlign.center,
                  ),
                  const SizedBox(height: 15),
                  const Text(
                    'От 150 ₽',
                    style: TextStyle(
                      fontSize: 28,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                  const SizedBox(height: 4),
                  const Text(
                    'Первая проверка — 200 ₽. Далее цена снижается до 150 ₽ в зависимости от количества успешных платных отчётов.',
                    textAlign: TextAlign.center,
                    style: TextStyle(color: Colors.white70, fontSize: 12),
                  ),
                  const SizedBox(height: 10),
                  const Text(
                    'Источники истории пока не подключены. Оплата и списание средств не выполняются.',
                    textAlign: TextAlign.center,
                    style: TextStyle(color: Colors.orangeAccent, fontSize: 12),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}