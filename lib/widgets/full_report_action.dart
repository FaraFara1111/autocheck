import 'dart:convert';

import 'package:flutter/material.dart';

import '../services/auth_api.dart';

class FullReportAction extends StatefulWidget {
  final String vin;
  final String plate;

  const FullReportAction({
    super.key,
    required this.vin,
    required this.plate,
  });

  @override
  State<FullReportAction> createState() => _FullReportActionState();
}

class _FullReportActionState extends State<FullReportAction> {
  bool _loading = false;
  bool _hasReport = false;

  Future<void> _requestReport({bool forceRefresh = false}) async {
    if (_loading) return;
    if (forceRefresh) {
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (dialogContext) => AlertDialog(
          title: const Text('Обновить полный отчёт?'),
          content: const Text(
            'Будет выполнена новая проверка автомобиля и списана одна проверка с баланса.',
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(dialogContext, false),
              child: const Text('Отмена'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(dialogContext, true),
              child: const Text('Обновить за 1 проверку'),
            ),
          ],
        ),
      );
      if (confirmed != true || !mounted) return;
    }
    setState(() => _loading = true);
    try {
      final result = await AuthApi.fullReport(
        vin: widget.vin.isEmpty ? null : widget.vin,
        plate: widget.plate.isEmpty ? null : widget.plate,
        forceRefresh: forceRefresh,
      );
      if (!mounted) return;
      setState(() => _hasReport = true);
      final report = result['report'];
      await showDialog<void>(
        context: context,
        builder: (dialogContext) => AlertDialog(
          title: const Text('Полный отчёт получен'),
          content: SizedBox(
            width: 520,
            child: SingleChildScrollView(
              child: SelectableText(
                const JsonEncoder.withIndent('  ').convert(report ?? result),
                style: const TextStyle(fontSize: 12),
              ),
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(dialogContext),
              child: const Text('Закрыть'),
            ),
          ],
        ),
      );
      try {
        await AuthApi.acknowledgeFullReport(
          idempotencyKey: result['_autocheck_idempotency_key']?.toString() ?? '',
          vin: result['_autocheck_vin']?.toString(),
          plate: result['_autocheck_plate']?.toString(),
          token: result['_autocheck_session_token']?.toString() ?? '',
        );
      } catch (_) {
        if (!mounted) return;
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text(
              'Отчёт уже показан. Не удалось подтвердить получение; ключ сохранён для безопасного повтора.',
            ),
          ),
        );
      }
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Не удалось получить полный отчёт: $error')),
      );
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Card(
      color: Colors.blue.withValues(alpha: 0.15),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Icon(Icons.lock_open, size: 40, color: Colors.blue),
            const SizedBox(height: 10),
            const Text(
              'Полный отчёт AutoCheck',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 8),
            const Text(
              'Подробная история автомобиля из ApiPoint. Для получения отчёта нужна доступная проверка на балансе.',
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 14),
            ElevatedButton.icon(
              onPressed: _loading ? null : _requestReport,
              icon: _loading
                  ? const SizedBox(
                      width: 18,
                      height: 18,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.description),
              label: Text(_loading ? 'Формируем отчёт…' : 'Получить полный отчёт'),
            ),
            if (_hasReport) ...[
              const SizedBox(height: 8),
              OutlinedButton.icon(
                onPressed: _loading ? null : () => _requestReport(forceRefresh: true),
                icon: const Icon(Icons.refresh),
                label: const Text('Заказать обновлённый отчёт'),
              ),
            ],
            const SizedBox(height: 6),
            const Text(
              'Повторное открытие уже полученного отчёта не списывает проверку. Обновление — отдельная покупка за 1 проверку. Списание происходит только после получения непустого отчёта. Вызов ApiPoint платный для владельца сервиса.',
              textAlign: TextAlign.center,
              style: TextStyle(color: Colors.white60, fontSize: 11),
            ),
          ],
        ),
      ),
    );
  }
}
