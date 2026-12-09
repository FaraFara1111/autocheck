import 'package:flutter/material.dart';
import '../services/auth_api.dart';

class AdminScreen extends StatefulWidget {
  const AdminScreen({super.key});

  @override
  State<AdminScreen> createState() => _AdminScreenState();
}

class _AdminScreenState extends State<AdminScreen> {
  Map<String, dynamic>? _overview;
  List<Map<String, dynamic>> _users = [];
  bool _loading = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() { _loading = true; _error = null; });
    try {
      final results = await Future.wait([
        AuthApi.adminOverview(),
        AuthApi.adminUsers(),
      ]);
      if (!mounted) return;
      setState(() {
        _overview = results[0] as Map<String, dynamic>;
        _users = results[1] as List<Map<String, dynamic>>;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() { _error = e.toString(); _loading = false; });
    }
  }

  Future<void> _adjustWallet(Map<String, dynamic> user) async {
    final amount = TextEditingController(text: '1');
    final reason = TextEditingController(text: 'Начисление администратором');
    String bucket = 'gift_checks';
    final result = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (context, setDialogState) => AlertDialog(
          title: const Text('Изменить баланс'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(user['email']?.toString() ?? ''),
              const SizedBox(height: 12),
              DropdownButtonFormField<String>(
                value: bucket,
                decoration: const InputDecoration(labelText: 'Тип проверок'),
                items: const [
                  DropdownMenuItem(value: 'gift_checks', child: Text('Подарочные')),
                  DropdownMenuItem(value: 'paid_checks', child: Text('Купленные')),
                ],
                onChanged: (v) => setDialogState(() => bucket = v ?? 'gift_checks'),
              ),
              TextField(
                controller: amount,
                keyboardType: const TextInputType.numberWithOptions(signed: true),
                decoration: const InputDecoration(labelText: 'Количество (+ начислить, − списать)'),
              ),
              TextField(
                controller: reason,
                decoration: const InputDecoration(labelText: 'Причина операции'),
              ),
            ],
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('Отмена')),
            ElevatedButton(onPressed: () => Navigator.pop(dialogContext, true), child: const Text('Применить')),
          ],
        ),
      ),
    );
    if (result != true) return;
    final value = int.tryParse(amount.text.trim());
    if (value == null || value == 0) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Введите ненулевое целое число')));
      return;
    }
    try {
      await AuthApi.adminAdjustWallet(
        email: user['email'].toString(),
        delta: value,
        bucket: bucket,
        reason: reason.text.trim(),
      );
      await _load();
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Баланс обновлён')));
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.toString())));
    }
  }

  Future<void> _adjustMoney(Map<String, dynamic> user) async {
    final amount = TextEditingController(text: '500');
    final reason = TextEditingController(text: 'Корректировка администратором');
    final result = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('Изменить рублёвый баланс'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(user['email']?.toString() ?? ''),
            const SizedBox(height: 12),
            TextField(
              controller: amount,
              keyboardType: const TextInputType.numberWithOptions(signed: true),
              decoration: const InputDecoration(labelText: 'Сумма ₽ (+ начислить, − списать)'),
            ),
            TextField(
              controller: reason,
              decoration: const InputDecoration(labelText: 'Причина операции'),
            ),
          ],
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('Отмена')),
          ElevatedButton(onPressed: () => Navigator.pop(dialogContext, true), child: const Text('Применить')),
        ],
      ),
    );
    if (result != true) return;
    final value = int.tryParse(amount.text.trim());
    if (value == null || value == 0) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Введите ненулевую сумму')));
      return;
    }
    try {
      await AuthApi.adminAdjustMoney(
        email: user['email'].toString(),
        deltaRub: value,
        reason: reason.text.trim(),
      );
      await _load();
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Рублёвый баланс обновлён')));
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.toString())));
    }
  }

  Future<void> _createPromo() async {
    final code = TextEditingController();
    final count = TextEditingController(text: '1');
    final limit = TextEditingController();
    final label = TextEditingController();
    final result = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('Создать промокод'),
        content: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              TextField(controller: code, textCapitalization: TextCapitalization.characters, decoration: const InputDecoration(labelText: 'Код')),
              TextField(controller: count, keyboardType: TextInputType.number, decoration: const InputDecoration(labelText: 'Подарочных проверок')),
              TextField(controller: limit, keyboardType: TextInputType.number, decoration: const InputDecoration(labelText: 'Лимит активаций (пусто — без лимита)')),
              TextField(controller: label, decoration: const InputDecoration(labelText: 'Описание')),
            ],
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('Отмена')),
          ElevatedButton(onPressed: () => Navigator.pop(dialogContext, true), child: const Text('Создать')),
        ],
      ),
    );
    if (result != true) return;
    final giftChecks = int.tryParse(count.text.trim());
    final maxActivations = limit.text.trim().isEmpty ? null : int.tryParse(limit.text.trim());
    if (code.text.trim().isEmpty || giftChecks == null || giftChecks < 1 ||
        (limit.text.trim().isNotEmpty && (maxActivations == null || maxActivations < 1))) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Проверьте код, количество и лимит')));
      return;
    }
    try {
      final created = await AuthApi.adminCreatePromo(
        code: code.text.trim(),
        giftChecks: giftChecks,
        maxActivations: maxActivations,
        label: label.text.trim().isEmpty ? null : label.text.trim(),
      );
      if (mounted) {
        await showDialog<void>(
          context: context,
          builder: (ctx) => AlertDialog(
            title: const Text('Промокод создан'),
            content: SelectableText('${created['code']}\nПроверок: ${created['gift_checks']}'),
            actions: [TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Готово'))],
          ),
        );
      }
      await _load();
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.toString())));
    }
  }

  Widget _metric(String title, Object? value, IconData icon) {
    return Card(
      child: ListTile(
        leading: Icon(icon, color: Colors.blueAccent),
        title: Text(title),
        trailing: Text('${value ?? 0}', style: const TextStyle(fontSize: 22, fontWeight: FontWeight.bold)),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final data = _overview ?? {};
    return Scaffold(
      appBar: AppBar(
        title: const Text('Админ-панель AutoCheck'),
        actions: [IconButton(onPressed: _load, icon: const Icon(Icons.refresh), tooltip: 'Обновить')],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _error != null
              ? Center(child: Padding(
                  padding: const EdgeInsets.all(24),
                  child: Column(mainAxisSize: MainAxisSize.min, children: [
                    Text(_error!, textAlign: TextAlign.center),
                    const SizedBox(height: 12),
                    ElevatedButton(onPressed: _load, child: const Text('Повторить')),
                  ]),
                ))
              : RefreshIndicator(
                  onRefresh: _load,
                  child: ListView(
                    padding: const EdgeInsets.all(16),
                    children: [
                      const Text('Общая статистика', style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold)),
                      _metric('Пользователей', data['users_total'], Icons.people),
                      _metric('Купленных проверок на балансах', data['paid_checks_available'], Icons.account_balance_wallet),
                      _metric('Подарочных проверок', data['gift_checks_available'], Icons.card_giftcard),
                      _metric('Активных промокодов', data['active_promocodes'], Icons.discount),
                      _metric('Операций по балансам', data['wallet_operations'], Icons.receipt_long),
                      _metric('Денежный баланс пользователей, ₽', data['ruble_balance_total'], Icons.currency_ruble),
                      _metric('Успешных платных отчётов', data['successful_paid_reports'], Icons.verified),
                      const SizedBox(height: 18),
                      SizedBox(height: 48, child: ElevatedButton.icon(
                        onPressed: _createPromo,
                        icon: const Icon(Icons.add),
                        label: const Text('Создать промокод'),
                      )),
                      const SizedBox(height: 22),
                      const Text('Пользователи', style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold)),
                      if (_users.isEmpty)
                        const Card(child: ListTile(title: Text('Пользователей пока нет')))
                      else
                        ..._users.map((user) {
                          final total = (user['paid_checks'] as num? ?? 0) + (user['gift_checks'] as num? ?? 0);
                          return Card(
                            child: ListTile(
                              title: Text(user['email']?.toString() ?? 'Без почты'),
                              subtitle: Text('Рубли: ${user['balance_rub'] ?? 0} ₽ • Платных отчётов: ${user['paid_report_count'] ?? 0}\nКуплено проверок: ${user['paid_checks'] ?? 0} • Подарено: ${user['gift_checks'] ?? 0} • Всего: $total'),
                              trailing: Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  IconButton(
                                    tooltip: 'Изменить рублёвый баланс',
                                    icon: const Icon(Icons.currency_ruble),
                                    onPressed: () => _adjustMoney(user),
                                  ),
                                  IconButton(
                                    tooltip: 'Изменить проверки',
                                    icon: const Icon(Icons.confirmation_number_outlined),
                                    onPressed: () => _adjustWallet(user),
                                  ),
                                ],
                              ),
                            ),
                          );
                        }),
                      const SizedBox(height: 20),
                    ],
                  ),
                ),
    );
  }
}
