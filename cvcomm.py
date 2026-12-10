import logging
import math
import struct
import time
import usb.core
import usb.util

def to_hex(val):
	return ' '.join([bytes([i]).hex() for i in val])

class ControlVaultCommunicator:
	def __init__(self, device, spi_master=0x01, spi_slave=0x00, spi_crc=0x00):
		self.logger = logging.getLogger(__name__)
		self.device = device
		self.bulk_in, self.bulk_out = self._find_endpoints()

		self.spi_master = spi_master
		self.spi_slave = spi_slave
		self.spi_crc = spi_crc
		self.spi_slave_prefix = struct.pack('>BB', self.spi_slave, self.spi_crc)

	def ctrl_transfer(self, *args, **kwargs):
		self.logger.debug('Control: {} {}'.format(args, kwargs))
		return self.device.ctrl_transfer(*args, **kwargs)

	def write(self, *args, **kwargs):
		return self.bulk_out.write(*args, **kwargs)

	def read(self, *args, **kwargs):
		return self.bulk_in.read(*args, **kwargs)

	def send_packet(self, payload):
		length = len(payload)
		packet = struct.pack('>BBH', self.spi_master, self.spi_crc, length) + payload
		self.logger.debug('Put: {}'.format(to_hex(packet)))
		self.write(packet)

	def recv_packet(self):
		packet = self.read(64, timeout=5000).tobytes()
		while packet == self.KEEP_ALIVE:
			packet = self.read(64, timeout=5000).tobytes()
		tag = packet[0:2]
		if tag != self.spi_slave_prefix:
			raise Exception('Unknown tag: {}'.format(tag.hex()))
		length = packet[2:4]
		length = struct.unpack('>H', length)[0]

		for i in range(0, math.ceil(length/64) - 1):
			packet += self.read(64).tobytes()

		self.logger.debug('Got: {}'.format(to_hex(packet)))
		return packet[4:]

	def talk(self, exchange):
		for packet in exchange:
			self.send_packet(bytes.fromhex(packet))
			data = self.recv_packet()

			if data[1] == 0x61:
				packet = self.recv_packet()

	KEEP_ALIVE = b'\xff\xff\xff\x00'
	CARD_GONE_AFTER = 5.0

	def let_previous_card_go(self, wait=8.0):
		"""Make sure no card is still active from a previous session.

		If the reader was in use (e.g. the service restarted), the controller
		keeps a card in the field active for a few seconds and queues
		keep-alive frames. Resetting it during that time loses the card until
		it is taken out of the field. Wait, without reading, for the
		controller to drop it, then throw away the queued frames.
		"""
		if self._read_pending() != self.KEEP_ALIVE:
			return
		self.logger.info('A card is still active from a previous session, waiting {:.0f} s'.format(wait))
		time.sleep(wait)
		while self._read_pending() is not None:
			pass

	def _read_pending(self):
		try:
			return self.read(64, timeout=200).tobytes()
		except usb.core.USBTimeoutError:
			return None

	def keep_reading(self, on_resume=None):
		"""Read BULK IN forever, until the device goes away.

		While a card is in the field, the ControlVault 3 controller sends a
		4-byte frame (ff ff ff 00) about every 2.4 s on BULK IN. If nobody
		reads it, the card is dropped from the contactless CCID slot after a
		few seconds and is not seen again until NFC is turned on again.

		on_resume is called when the system comes back from suspend, as the
		controller has to be set up again then.
		"""
		card_present = False
		last_keep_alive = 0.0
		sleep_offset = self._sleep_offset()
		while True:
			try:
				packet = self.read(64, timeout=1000).tobytes()
			except usb.core.USBTimeoutError:
				packet = None

			offset = self._sleep_offset()
			if offset - sleep_offset > 2.0:
				self.logger.info('System resumed from suspend')
				sleep_offset = offset
				card_present = False
				if on_resume is not None:
					on_resume()
				continue

			now = time.monotonic()
			if packet == self.KEEP_ALIVE:
				last_keep_alive = now
				if not card_present:
					card_present = True
					self.logger.info('Card in the field')
			elif packet is not None:
				self.logger.debug('Got (unsolicited): {}'.format(to_hex(packet)))

			if card_present and now - last_keep_alive > self.CARD_GONE_AFTER:
				card_present = False
				self.logger.info('Card left the field')

	@staticmethod
	def _sleep_offset():
		# CLOCK_MONOTONIC stops during suspend, CLOCK_BOOTTIME does not.
		return time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()

	def _find_endpoints(self):
		self.logger.debug('Enumerating interfaces...')
		configuration = self.device.get_active_configuration()
		bcm_interface = None
		has_contacted = False
		has_contactless = False
		for interface in configuration:
			if interface.bInterfaceClass == 0xff:
				if bcm_interface is not None:
					raise Exception('More than one vendor-specific interface found!')
				bcm_interface = interface
			if interface.bInterfaceClass == 0xb:
				if interface.iInterface == 0x5:
					has_contacted = True
				if interface.iInterface == 0x6:
					has_contactless = True
		if not has_contactless:
			raise Exception('No contactless reader on this device!')
		if bcm_interface is None:
			raise Exception('Cannot find vendor-specific interface')
		self.logger.debug('Interface found: {}'.format(bcm_interface._str()))

		self.logger.debug('Enumerating endpoints...')
		bulk_in = None
		bulk_out = None
		for endpoint in bcm_interface:
			if endpoint.bmAttributes & usb.util._ENDPOINT_TRANSFER_TYPE_MASK == usb.util.ENDPOINT_TYPE_BULK:
				if endpoint.bEndpointAddress & usb.util._ENDPOINT_DIR_MASK == usb.util.ENDPOINT_IN:
					if bulk_in is not None:
						raise Exception('More than one BULK IN endpoint found!')
					bulk_in = endpoint
					self.logger.debug('BULK IN found: {}'.format(bulk_in._str()))
				if endpoint.bEndpointAddress & usb.util._ENDPOINT_DIR_MASK == usb.util.ENDPOINT_OUT:
					if bulk_out is not None:
						raise Exception('More than one BULK OUT endpoint found!')
					bulk_out = endpoint
					self.logger.debug('BULK OUT found: {}'.format(bulk_out._str()))

		if bulk_in is None:
			raise Exception('BULK IN endpoint not found!')
		if bulk_out is None:
			raise Exception('BULK OUT endpoint not found!')

		self.logger.debug('Endpoint discovery successful.')
		return bulk_in, bulk_out
