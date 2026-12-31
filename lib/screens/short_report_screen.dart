import 'dart:convert';

import 'package:flutter/material.dart';

import '../widgets/full_report_action.dart';

class ShortReportScreen extends StatelessWidget {
  final String vin;
  final String plate;
  final Map<String, dynamic> result;

  const ShortReportScreen({
    super.key,
    required this.vin,
    required this.plate,
    required this.result,
  });

  String _pretty(dynamic value) {
    if (value == null) return 'Источник не вернул подробные данные.';
    if (value is String) return value;
    try {
      return const JsonEncoder.withIndent('  ').convert(value);
    } catch (_) {
      return value.toString();
    }
  }

  @override
  Widget build(BuildContext context) {
    final data = result['data'];
    final resolvedVin = result['vin']?.toString() ?? vin;
    final resolvedPlate = result['plate']?.toString() ?? plate;

    return Scaffold(
      appBar: AppBar(title: const Text('Краткий отчёт AutoCheck')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Card(
            color: const Color(0xFF17243A),
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Row(
                    children: [
                      Icon(Icons.check_circle, color: Colors.greenAccent),
                      SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          'Краткая проверка выполнена',
                          style: TextStyle(fontWeight: FontWeight.bold, fontSize: 17),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  if (resolvedPlate.isNotEmpty) Text('Госномер: $resolvedPlate'),
                  if (resolvedVin.isNotEmpty) Text('VIN: $resolvedVin'),
                  const SizedBox(height: 8),
                  const Text(
                    'Это предварительные сведения. Для подробной истории используйте полный отчёт.',
                    style: TextStyle(color: Colors.white70, fontSize: 12),
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 12),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: SelectableText(
                _pretty(data),
                style: const TextStyle(fontSize: 12, height: 1.45),
              ),
            ),
          ),
          const SizedBox(height: 16),
          FilledButton.icon(
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(
                builder: (_) => Scaffold(
                  appBar: AppBar(title: const Text('Полный отчёт AutoCheck')),
                  body: ListView(
                    padding: const EdgeInsets.all(16),
                    children: [
                      FullReportAction(vin: resolvedVin, plate: resolvedPlate),
                    ],
                  ),
                ),
              ),
            ),
            icon: const Icon(Icons.description_outlined),
            label: const Text('Перейти к полному отчёту'),
          ),
          const SizedBox(height: 8),
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: const Text('Вернуться на главную'),
          ),
        ],
      ),
    );
  }
}
