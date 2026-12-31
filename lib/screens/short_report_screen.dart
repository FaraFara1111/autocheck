import 'package:flutter/material.dart';

import '../widgets/full_report_action.dart';

class ShortReportScreen extends StatelessWidget {
  final String vin;
  final String plate;
  final Map<String, dynamic> result;
  final VoidCallback? onInsufficientBalance;

  const ShortReportScreen({
    super.key,
    required this.vin,
    required this.plate,
    required this.result,
    this.onInsufficientBalance,
  });

  String _value(Map data, List<String> keys, {String fallback = '—'}) {
    for (final key in keys) {
      final value = data[key];
      if (value != null && value.toString().trim().isNotEmpty) return value.toString().trim();
    }
    return fallback;
  }

  Widget _specRow(String label, String value) {
    if (value == '—') return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 7),
      child: Row(children: [
        Expanded(child: Text(label, style: const TextStyle(color: Colors.white60))),
        const SizedBox(width: 12),
        Expanded(child: Text(value, textAlign: TextAlign.end, style: const TextStyle(fontWeight: FontWeight.w600))),
      ]),
    );
  }

  @override
  Widget build(BuildContext context) {
    final data = result['data'] is Map ? Map<String, dynamic>.from(result['data'] as Map) : <String, dynamic>{};
    final make = _value(data, ['Marka', 'marka', 'make', 'brand']);
    final model = _value(data, ['Model', 'model']);
    final year = _value(data, ['Year', 'year']);
    final color = _value(data, ['Color', 'color']);
    final volume = _value(data, ['Volume', 'volume']);
    final power = _value(data, ['HorsePower', 'horsePower', 'power']);
    final imageUrl = _value(data, ['Image', 'image']);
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
            clipBehavior: Clip.antiAlias,
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              if (imageUrl.startsWith('https://'))
                SizedBox(height: 170, child: Image.network(imageUrl, fit: BoxFit.cover,
                  errorBuilder: (_, __, ___) => const SizedBox(height: 90, child: Center(child: Icon(Icons.directions_car, size: 56)))) )
              else
                const SizedBox(height: 90, child: Center(child: Icon(Icons.directions_car, size: 56, color: Colors.blue))),
              Padding(padding: const EdgeInsets.all(16), child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text([make, model].where((v) => v != '—').join(' ').isEmpty ? 'Автомобиль' : [make, model].where((v) => v != '—').join(' '), style: const TextStyle(fontSize: 21, fontWeight: FontWeight.bold)),
                const Divider(height: 24),
                _specRow('📅 Год выпуска', year),
                _specRow('🎨 Цвет', color),
                _specRow('⚙️ Объём двигателя', volume == '—' ? '—' : '$volume см³'),
                _specRow('🐎 Мощность', power == '—' ? '—' : '$power л.с.'),
                _specRow('🔢 VIN', resolvedVin),
                _specRow('🚘 Госномер', resolvedPlate),
              ])),
            ]),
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
                      FullReportAction(
                        vin: resolvedVin,
                        plate: resolvedPlate,
                        onInsufficientBalance: onInsufficientBalance,
                      ),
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
