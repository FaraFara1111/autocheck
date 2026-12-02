import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

class InspectionChecklistScreen extends StatefulWidget {
  final String vehicleId;
  const InspectionChecklistScreen({super.key, required this.vehicleId});

  @override
  State<InspectionChecklistScreen> createState() => _InspectionChecklistScreenState();
}

class _InspectionChecklistScreenState extends State<InspectionChecklistScreen> {
  static const _items = [
    'Сверить VIN на кузове с документами',
    'Проверить ПТС / ЭПТС и СТС',
    'Проверить ограничения и залоги по официальным источникам',
    'Осмотреть кузов на следы ремонта и коррозии',
    'Проверить стёкла, фары и световые приборы',
    'Проверить двигатель на течи и посторонние шумы',
    'Проверить коробку передач',
    'Проверить подвеску и тормоза',
    'Проверить работу электроники и кондиционера',
    'Сверить показания одометра с историей обслуживания',
    'Провести тест-драйв',
    'Проверить комплект ключей и документов',
  ];

  late final String _storageKey;
  final Set<int> _completed = {};
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    final safeId = widget.vehicleId.replaceAll(RegExp(r'[^A-Za-z0-9]'), '_');
    _storageKey = 'autocheck_checklist_$safeId';
    _load();
  }

  Future<void> _load() async {
    final prefs = await SharedPreferences.getInstance();
    final values = prefs.getStringList(_storageKey) ?? [];
    if (!mounted) return;
    setState(() {
      _completed.addAll(values.map(int.tryParse).whereType<int>());
      _loading = false;
    });
  }

  Future<void> _toggle(int index, bool? checked) async {
    setState(() {
      if (checked == true) {
        _completed.add(index);
      } else {
        _completed.remove(index);
      }
    });
    final prefs = await SharedPreferences.getInstance();
    await prefs.setStringList(
      _storageKey,
      _completed.map((value) => value.toString()).toList(),
    );
  }

  @override
  Widget build(BuildContext context) {
    final progress = _completed.length / _items.length;
    return Scaffold(
      appBar: AppBar(title: const Text('Осмотр автомобиля')),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              padding: const EdgeInsets.all(16),
              children: [
                Card(
                  child: Padding(
                    padding: const EdgeInsets.all(16),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text('Выполнено: ${_completed.length} из ${_items.length}',
                            style: const TextStyle(fontWeight: FontWeight.bold)),
                        const SizedBox(height: 10),
                        LinearProgressIndicator(value: progress),
                      ],
                    ),
                  ),
                ),
                const SizedBox(height: 10),
                ...List.generate(_items.length, (index) => Card(
                  child: CheckboxListTile(
                    value: _completed.contains(index),
                    onChanged: (value) => _toggle(index, value),
                    controlAffinity: ListTileControlAffinity.leading,
                    title: Text(_items[index]),
                  ),
                )),
                TextButton.icon(
                  onPressed: () async {
                    setState(_completed.clear);
                    final prefs = await SharedPreferences.getInstance();
                    await prefs.remove(_storageKey);
                  },
                  icon: const Icon(Icons.restart_alt),
                  label: const Text('Сбросить чек-лист'),
                ),
              ],
            ),
    );
  }
}
