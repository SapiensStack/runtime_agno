const { test } = require('node:test')
const assert = require('node:assert/strict')
const { policy } = require('../agent/desktop-network.cjs')

const site = new URL('https://demo.example/')
const resolve = address => async () => [{ address, family: address.includes(':') ? 6 : 4 }]

test('empty origins accepts public HTTP(S) only and checks every resolution', async () => {
  const p = policy(' ')
  assert.equal(p.allowed('file:///tmp/page'), false)
  for (const ip of ['1.1.1.1', '2606:4700:4700::1111'])
    assert.equal(await p.destination(site, resolve(ip)), ip)
  for (const ip of ['127.0.0.1', '10.0.0.1', '172.16.1.1', '192.168.1.1', '100.64.1.1',
    '::1', '::ffff:10.0.0.1', 'fd00::1', 'fe80::1', '169.254.169.254'])
    await assert.rejects(p.destination(site, resolve(ip)), /Address denied/)
})

test('explicit origins permit exact local sites but exclude metadata', async () => {
  const p = policy('https://demo.example, http://localhost:8090')
  assert.equal(await p.destination(site, resolve('10.0.0.1')), '10.0.0.1')
  assert.equal(p.allowed('http://localhost:8090/test'), true)
  for (const url of ['https://localhost:8090', 'http://localhost:8080', 'https://other.example'])
    assert.equal(p.allowed(url), false)
  for (const ip of ['169.254.169.254', '::ffff:169.254.169.254', 'fd00:ec2::254', '100.100.100.200'])
    await assert.rejects(p.destination(site, resolve(ip)), /Address denied/)
  for (const value of [',', '*', 'file:///tmp', 'https://demo.example/login'])
    assert.throws(() => policy(value))
})
